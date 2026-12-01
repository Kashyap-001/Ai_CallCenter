# -*- coding: utf-8 -*-
"""Knowledge document sections — storage and customer-question matching."""
import json
import logging
import math
import re

import requests

from odoo import api, fields, models

from odoo.addons.kashyap_ai_callcenter.models.log_utils import apply_method_logging

_logger = logging.getLogger(__name__)

DEFAULT_LOCAL_EMBEDDING_MODEL = "nomic-ai/nomic-embed-text-v1.5"

# One ONNX model instance per worker process, keyed by model name — loading is the
# expensive part (a few hundred ms to a couple seconds, plus a one-time download on
# first use); every embedding call after that is tens of milliseconds.
_LOCAL_EMBEDDING_MODELS = {}


class AICallcenterKnowledgeChunk(models.Model):
    _name = "ai.callcenter.knowledge.chunk"
    _description = "AI Call Center Knowledge Section"
    _order = "document_id, sequence, id"

    document_id = fields.Many2one(
        "ai.callcenter.knowledge.document",
        string="Document",
        required=True,
        ondelete="cascade",
        index=True,
    )
    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    content = fields.Text(required=True)
    chunk_type = fields.Selection(
        [
            ("text", "Text section"),
            ("qa", "Question & Answer"),
            ("option", "Menu option"),
        ],
        default="text",
        required=True,
        index=True,
    )
    option_key = fields.Char(
        string="Option Key",
        help="Number or keyword the customer can type (e.g. 1, pricing).",
    )
    option_label = fields.Char(
        string="Option Label",
        help="Short label shown in the menu (e.g. Pricing, Delivery).",
    )
    question_text = fields.Char(
        string="Question",
        help="Question generated or parsed for Q&A knowledge chunks.",
    )
    answer_text = fields.Text(
        string="Answer",
        help="Direct answer generated or parsed for Q&A knowledge chunks.",
    )
    # Cap on the raw keyword-occurrence score used in search_relevant's hybrid blend —
    # see the comment at its one use site for why this exists.
    _MAX_KEYWORD_SCORE = 20
    _MCQ_OPTION_IN_CONTENT = re.compile(
        r"^\s*(?:[-*•]\s*)?(?:\(([A-Da-d])\)|([A-Da-d])\s*[\).:\-])\s*(.+?)\s*$",
        re.MULTILINE | re.IGNORECASE,
    )
    _MCQ_KEY_IN_CONTENT = re.compile(
        r"^Correct\s+Answer:\s*([A-Da-d])\s*$",
        re.MULTILINE | re.IGNORECASE,
    )
    page_from = fields.Integer(string="From Page")
    page_to = fields.Integer(string="To Page")
    active = fields.Boolean(related="document_id.active", store=True)
    is_auto_learned = fields.Boolean(
        default=False,
        index=True,
        help="True when this Q&A was auto-extracted from a verified conversation/ticket "
             "resolution rather than authored in an uploaded document.",
    )
    source_conversation_id = fields.Many2one(
        "ai.callcenter.conversation",
        string="Source Conversation",
        ondelete="set null",
    )
    embedding = fields.Text(
        help="JSON-encoded embedding vector for semantic search. Stored as plain text — "
             "no vector database extension required.",
    )
    embedding_model = fields.Char(
        help="Embedding model that generated the current vector, so a config change "
             "can be detected and the vector regenerated.",
    )

    def init(self):
        """Add a native Postgres full-text-search column — no vector DB, no new dependency.

        ``fts`` is a STORED generated column (Postgres maintains it automatically on
        insert/update, no trigger needed) combining name/content/question/answer, plus a
        GIN index for fast ``@@`` lookups. Not declared as an Odoo field — only accessed
        via raw SQL in ``_fts_scores`` below.
        """
        super().init()
        self.env.cr.execute("""
            ALTER TABLE ai_callcenter_knowledge_chunk
            ADD COLUMN IF NOT EXISTS fts tsvector GENERATED ALWAYS AS (
                to_tsvector('english',
                    coalesce(name, '') || ' ' || coalesce(content, '') || ' ' ||
                    coalesce(question_text, '') || ' ' || coalesce(answer_text, '')
                )
            ) STORED
        """)
        self.env.cr.execute("""
            CREATE INDEX IF NOT EXISTS ai_callcenter_knowledge_chunk_fts_idx
            ON ai_callcenter_knowledge_chunk USING GIN (fts)
        """)

    @api.model
    def _get_embedding_config(self):
        icp = self.env["ir.config_parameter"].sudo()
        if icp.get_param("kashyap_ai_callcenter.embedding_enabled", "False") not in ("True", "1", True):
            return None
        provider = (icp.get_param("kashyap_ai_callcenter.embedding_provider") or "api").strip()
        if provider == "local":
            model = (icp.get_param("kashyap_ai_callcenter.embedding_model_local") or "").strip()
            return {"provider": "local", "model": model or DEFAULT_LOCAL_EMBEDDING_MODEL}
        model = (icp.get_param("kashyap_ai_callcenter.embedding_model") or "").strip()
        url = (icp.get_param("kashyap_ai_callcenter.embedding_api_url") or "").strip()
        key = (icp.get_param("kashyap_ai_callcenter.embedding_api_key") or "").strip()
        if not url or not key:
            return None
        return {"provider": "api", "url": url, "key": key, "model": model or "text-embedding-3-small"}

    @api.model
    def _get_local_embedding_model(self, model_name):
        """Lazy-imported on purpose: fastembed is an optional dependency (see
        requirements.txt) only needed by admins who actually pick the local provider —
        the module must still install/run fine for everyone using the API provider
        (or no embeddings at all) without fastembed present."""
        if model_name not in _LOCAL_EMBEDDING_MODELS:
            from fastembed import TextEmbedding

            cache_dir = self.env["ir.attachment"]._filestore() + "/fastembed_cache"
            _LOCAL_EMBEDDING_MODELS[model_name] = TextEmbedding(
                model_name=model_name, cache_dir=cache_dir
            )
        return _LOCAL_EMBEDDING_MODELS[model_name]

    @api.model
    def _generate_embeddings_local(self, texts, model_name):
        try:
            model = self._get_local_embedding_model(model_name)
            return [vector.tolist() for vector in model.embed(texts)]
        except ImportError:
            _logger.warning(
                "AI Call Center: local embedding provider is selected but the 'fastembed' "
                "Python package isn't installed — add it from requirements.txt. "
                "Falling back to no embeddings for this call."
            )
            return None
        except Exception:
            _logger.warning("AI Call Center: local embedding generation failed", exc_info=True)
            return None

    @api.model
    def _generate_embeddings_batch(self, texts, config=None):
        """Generate embeddings for several texts at once, via whichever provider is configured."""
        config = config or self._get_embedding_config()
        texts = [text[:8000] for text in texts if (text or "").strip()]
        if not config or not texts:
            return None
        if config["provider"] == "local":
            return self._generate_embeddings_local(texts, config["model"])
        try:
            response = requests.post(
                config["url"],
                headers={
                    "Authorization": f"Bearer {config['key']}",
                    "Content-Type": "application/json",
                },
                json={"model": config["model"], "input": texts},
                timeout=20,
            )
            response.raise_for_status()
            items = response.json().get("data") or []
            return [item["embedding"] for item in sorted(items, key=lambda item: item.get("index", 0))]
        except Exception:
            _logger.warning("AI Call Center: embedding request failed", exc_info=True)
            return None

    @api.model
    def _generate_embedding(self, text):
        vectors = self._generate_embeddings_batch([text])
        return vectors[0] if vectors else None

    @api.model
    def _cosine_similarity(self, vec_a, vec_b):
        if not vec_a or not vec_b or len(vec_a) != len(vec_b):
            return 0.0
        dot = sum(a * b for a, b in zip(vec_a, vec_b))
        mag_a = math.sqrt(sum(a * a for a in vec_a))
        mag_b = math.sqrt(sum(b * b for b in vec_b))
        if not mag_a or not mag_b:
            return 0.0
        return dot / (mag_a * mag_b)

    def _embeddable_text(self):
        self.ensure_one()
        if self.chunk_type == "qa":
            return f"{self.question_text or ''}\n{self.answer_text or self.content or ''}".strip()
        return (self.content or "").strip()

    def _refresh_embeddings(self):
        """(Re)generate the embedding vector for each chunk in this recordset, one batched API call."""
        config = self._get_embedding_config()
        if not config:
            return
        # L6 fix, 2026-08-05 audit: "option" chunks (menu entries, find_option_match's own
        # exact-key matcher) are permanently excluded from every embedding-search domain
        # (search_relevant's candidate query filters to chunk_type in ('text', 'qa') for
        # the fts pass and excludes 'option' from the embedding pass too) - they can never
        # actually be matched via embeddings, so generating one for them was pure wasted
        # API/local-model cost on every create/write.
        texts_by_id = {
            chunk.id: chunk._embeddable_text() for chunk in self if chunk.chunk_type != "option"
        }
        texts_by_id = {cid: text for cid, text in texts_by_id.items() if text}
        if not texts_by_id:
            return
        vectors = self._generate_embeddings_batch(list(texts_by_id.values()), config=config)
        if not vectors or len(vectors) != len(texts_by_id):
            return
        for chunk_id, vector in zip(texts_by_id.keys(), vectors):
            self.browse(chunk_id).write({
                "embedding": json.dumps(vector),
                "embedding_model": config["model"],
            })

    @api.model_create_multi
    def create(self, vals_list):
        chunks = super().create(vals_list)
        chunks._refresh_embeddings()
        return chunks

    def write(self, vals):
        res = super().write(vals)
        if any(field in vals for field in ("content", "question_text", "answer_text", "chunk_type")):
            self._refresh_embeddings()
        return res

    @api.model
    def _tokenize_query(self, query):
        words = re.findall(r"\w{3,}", (query or "").lower())
        stopwords = {
            "the", "and", "for", "are", "but", "not", "you", "all", "can", "her",
            "was", "one", "our", "out", "day", "get", "has", "him", "his", "how",
            "its", "may", "new", "now", "old", "see", "two", "way", "who", "boy",
            "did", "let", "put", "say", "she", "too", "use", "what", "when",
            "where", "which", "with", "have", "this", "that", "from", "they",
            "will", "your", "about", "would", "there", "their", "please", "hello",
            "thanks", "thank", "answer", "question", "tell",
        }
        return [w for w in dict.fromkeys(words) if w not in stopwords]

    @api.model
    def _count_token_occurrences(self, text, token):
        """Whole-word occurrence count — plain substring counting would match "check"
        inside "checkout", causing unrelated content to win a keyword-score comparison."""
        return len(re.findall(rf"\b{re.escape(token)}\b", text or ""))

    @api.model
    def _normalize_for_match(self, text):
        text = re.sub(r"[^\w\s]", " ", (text or "").lower())
        return re.sub(r"\s+", " ", text).strip()

    @api.model
    def _looks_like_customer_question(self, query):
        query = (query or "").strip()
        if not query:
            return False
        if "?" in query:
            return True
        return bool(re.match(
            r"^(?:what|which|who|when|where|why|how|is|are|was|were|does|do|did|can|could)\b",
            query,
            re.I,
        ))

    @api.model
    def _extract_mcq_options_from_content(self, content):
        """Parse A)/B) option lines stored in chunk content."""
        options = {}
        for match in self._MCQ_OPTION_IN_CONTENT.finditer(content or ""):
            key = (match.group(1) or match.group(2)).upper()
            options[key] = match.group(3).strip()
        return options

    @api.model
    def _extract_mcq_answer_key(self, answer_text, content):
        """Return the correct MCQ letter from answer text or chunk content."""
        candidates = [(answer_text or "").strip()]
        content_answer = re.search(
            r"^Answer:\s*(.+)$",
            content or "",
            re.MULTILINE | re.IGNORECASE,
        )
        if content_answer:
            candidates.append(content_answer.group(1).strip())
        for candidate in candidates:
            if not candidate:
                continue
            for pattern in (
                r"^The correct answer is\s*(?:\(([A-Da-d])\)|([A-Da-d]))[\).]",
                r"^(?:Correct\s+)?(?:Answer|Ans)\s*[:.)-]\s*(?:\(([A-Da-d])\)|([A-Da-d]))\s*\.?$",
                r"^([A-Da-d])$",
            ):
                match = re.match(pattern, candidate, re.IGNORECASE)
                if match:
                    return (match.group(1) or match.group(2)).upper()
        content_match = self._MCQ_KEY_IN_CONTENT.search(content or "")
        if content_match:
            return content_match.group(1).upper()
        return None

    def resolve_answer_text(self):
        """Return the plain direct answer, resolving MCQ letters to option text."""
        self.ensure_one()
        answer = (self.answer_text or "").strip()
        doc = self.document_id
        if doc.content_type != "mcq":
            return answer or (self.content or "").strip()

        legacy = re.match(
            r"^The correct answer is\s*(?:\([A-Da-d]\)|[A-Da-d])\)\s*(.+?)\.?\s*$",
            answer,
            re.IGNORECASE,
        )
        if legacy:
            return legacy.group(1).strip()

        content = self.content or ""
        options = self._extract_mcq_options_from_content(content)
        correct_key = self._extract_mcq_answer_key(answer, content)
        if correct_key and options.get(correct_key):
            return doc._format_mcq_answer_text(correct_key, options)
        if answer and not re.match(r"^[A-Da-d]\.?$", answer, re.IGNORECASE):
            return answer
        if correct_key:
            return doc._format_mcq_answer_text(correct_key, options)
        return answer or content.strip()

    def _normalize_option_message(self, message):
        return re.sub(r"\s+", " ", (message or "").strip().lower())

    @api.model
    def _create_auto_learned_qa(
        self, question, answer, company_id=None, source_conversation=None, name_hint=None
    ):
        """Create an auto-learned Q&A chunk from a verified conversation/ticket resolution.

        Reuses the same chunk shape ``knowledge_document.py``'s ``_build_chunks_from_qa``
        produces, so the existing scoring/matching functions pick it up unmodified.
        """
        question = (question or "").strip()
        answer = (answer or "").strip()
        if not question or not answer:
            return self.browse()

        document = self.env["ai.callcenter.knowledge.document"]._get_or_create_auto_learned_document(
            company_id=company_id
        )
        last_chunk = self.search(
            [("document_id", "=", document.id)], order="sequence desc", limit=1
        )
        sequence = (last_chunk.sequence or 0) + 10
        name = name_hint or f"{document.name} — {question[:60]}"
        return self.create({
            "document_id": document.id,
            "sequence": sequence,
            "name": name,
            "content": f"Question: {question}\nAnswer: {answer}",
            "chunk_type": "qa",
            "question_text": question,
            "answer_text": answer,
            "is_auto_learned": True,
            "source_conversation_id": source_conversation.id if source_conversation else False,
        })

    @api.model
    def _availability_domain(self, company_id=None, team_id=None):
        """Extra domain leaves shared by every knowledge search: company/team scoping
        (blank on the document = visible to all) and expiry."""
        domain = []
        if company_id:
            domain.append(("document_id.company_id", "in", [company_id, False]))
        if team_id:
            domain.append(("document_id.team_id", "in", [team_id, False]))
        today = fields.Date.context_today(self)
        domain += [
            "|",
            ("document_id.expiry_date", "=", False),
            ("document_id.expiry_date", ">=", today),
        ]
        return domain

    @api.model
    def _qa_base_domain(self, company_id=None, team_id=None):
        domain = [
            ("document_id.active", "=", True),
            ("document_id.state", "=", "ready"),
            ("chunk_type", "=", "qa"),
            ("document_id.content_type", "in", ["qa", "mcq"]),
        ]
        domain += self._availability_domain(company_id=company_id, team_id=team_id)
        return domain

    @api.model
    def find_option_match(self, query, company_id=None, team_id=None):
        """Match customer message to a knowledge options menu entry."""
        msg = self._normalize_option_message(query)
        if not msg:
            return self.browse()

        domain = [
            ("document_id.active", "=", True),
            ("document_id.state", "=", "ready"),
            ("document_id.content_type", "=", "options"),
            ("chunk_type", "=", "option"),
        ]
        domain += self._availability_domain(company_id=company_id, team_id=team_id)

        chunks = self.search(domain, order="document_id, sequence, id")
        if not chunks:
            return self.browse()

        def _key_variants(chunk):
            key = (chunk.option_key or "").strip().lower()
            if not key:
                return []
            variants = {key, f"option {key}"}
            if key.isdigit():
                variants.add(f"{key}.")
                variants.add(f"{key})")
            return variants

        for chunk in chunks:
            if msg in _key_variants(chunk):
                return chunk

        for chunk in chunks:
            key = (chunk.option_key or "").strip().lower()
            if key and (msg.startswith(f"{key} ") or msg.endswith(f" {key}")):
                return chunk

        for chunk in chunks:
            label = (chunk.option_label or "").strip().lower()
            if not label:
                continue
            if msg == label or msg.startswith(f"{label} ") or msg.endswith(f" {label}"):
                return chunk
            if len(label) >= 4 and label in msg:
                return chunk

        tokens = self._tokenize_query(query)
        if len(tokens) == 1:
            token = tokens[0]
            for chunk in chunks:
                label = (chunk.option_label or "").strip().lower()
                key = (chunk.option_key or "").strip().lower()
                if token == key or (label and token in label.split()):
                    return chunk

        return self.browse()

    @api.model
    def _extract_question_number(self, query):
        """Return a question number from Q2, question 2, answer to question 2, or bare 2."""
        query_lower = (query or "").lower().strip()
        if not query_lower:
            return None

        if re.fullmatch(r"\d+", query_lower):
            return query_lower

        patterns = [
            r"(?:answer|solution)\s+(?:to|for)\s+(?:q(?:uestion)?\s*#?\s*)?(\d+)",
            r"(?:q(?:uestion)?\s*#?\s*)(\d+)",
            r"(?:question|number|no\.?)\s*(\d+)",
            r"^(\d+)[.)]$",
        ]
        for pattern in patterns:
            match = re.search(pattern, query_lower)
            if match:
                return match.group(1)
        return None

    @api.model
    def find_qa_by_number(self, number, company_id=None, team_id=None):
        if not number:
            return self.browse()
        return self.search(
            self._qa_base_domain(company_id=company_id, team_id=team_id)
            + [("option_key", "=", str(number))],
            order="document_id desc, id desc",
            limit=1,
        )

    @api.model
    def _score_qa_chunk(self, chunk, tokens, query):
        score = 0
        question_lower = (chunk.question_text or "").lower()
        content_lower = (chunk.content or "").lower()
        query_norm = self._normalize_for_match(query)
        question_norm = self._normalize_for_match(chunk.question_text)

        question_number = self._extract_question_number(query)
        if question_number and (chunk.option_key or "") == question_number:
            score += 100
        if question_number and re.search(rf"\bQ{re.escape(question_number)}\b", chunk.name or "", re.I):
            score += 40

        if query_norm and question_norm:
            if query_norm == question_norm:
                score += 90
            elif query_norm in question_norm:
                score += 55
            elif question_norm in query_norm:
                score += 45

        # Real bug, 2026-08-10 live behavioral check: raw .split() word sets include
        # generic sentence-structure words ("do", "you", "offer") that overlap with
        # ANY similarly-phrased FAQ question regardless of topic - "Do you offer any
        # kind of loyalty program?" scored 21 points of overlap against "Do you offer
        # free shipping?" purely from "do"/"you"/"offer", while the actual topic words
        # (loyalty/rewards/program/repeat/customers) matched nothing. Reuse the same
        # stopword-filtered token list already used elsewhere in this method, so the
        # overlap bonus only credits genuinely meaningful shared words.
        query_words = set(tokens)
        question_words = set(self._tokenize_query(chunk.question_text))
        if query_words and question_words:
            overlap = len(query_words & question_words)
            score += overlap * 7
            if query_words <= question_words:
                score += 15

        for token in tokens:
            if token in question_lower:
                score += 8
            elif token in content_lower:
                score += 1

        if len(query_norm) >= 12 and question_norm:
            question_core = question_norm.rstrip("?").strip()
            query_core = query_norm.rstrip("?").strip()
            if query_core and query_core in question_core:
                score += 35
            elif question_core and question_core in query_core:
                score += 25

        return score

    @api.model
    def _rank_qa_candidates(self, query, company_id=None, team_id=None):
        tokens = self._tokenize_query(query)
        domain = self._qa_base_domain(company_id=company_id, team_id=team_id)

        if tokens:
            # Real crash bug, 2026-08-10 live behavioral check: the "|" operator count
            # was computed from the FULL token list, but only the first 12 tokens are
            # ever actually appended as search terms below - any message with more
            # than 12 distinct meaningful words (not unusual for a real, wordy
            # customer message, not just an adversarial one) produced a malformed
            # Odoo domain (too many "|" operators for the actual leaf conditions) and
            # crashed find_qa_match/process_incoming_message outright. Cap first, then
            # size the "|" prefix from the SAME capped list.
            capped_tokens = tokens[:12]
            or_domain = ["|"] * (len(capped_tokens) * 2 - 1)
            for token in capped_tokens:
                or_domain.extend([
                    ("question_text", "ilike", token),
                    ("content", "ilike", token),
                ])
            candidates = self.search(domain + or_domain, limit=80)
        else:
            candidates = self.search(domain, limit=80)

        scored = []
        for chunk in candidates:
            score = self._score_qa_chunk(chunk, tokens, query)
            if score:
                scored.append((score, chunk.id, chunk))
        scored.sort(key=lambda row: (-row[0], row[1]))
        return scored

    @api.model
    def _pick_confident_qa_match(self, scored, min_score=5, query=None):
        if not scored:
            return self.browse()
        best_score, _best_id, best_chunk = scored[0]
        second_score = scored[1][0] if len(scored) > 1 else 0
        if best_score < min_score:
            return self.browse()
        tokens = self._tokenize_query(query) if query else []
        if len(tokens) <= 1:
            if best_score >= 40 and (best_score - second_score) >= 8:
                return best_chunk
            return self.browse()
        if best_score >= 25 and (best_score - second_score) >= 4:
            return best_chunk
        # Real bug, 2026-08-10 live behavioral check: this branch had no absolute floor
        # at all - when there's only ONE candidate (the common case for a niche/unusual
        # question), second_score defaults to 0, so ANY positive score - even a weak,
        # coincidental one - creates an artificially "wide" gap and wins. Confirmed
        # live: a completely unrelated FAQ ("Do you offer free shipping?") matched a
        # loyalty-program question this way. Require a real absolute score too, not
        # just a gap over an empty field.
        if best_score >= 20 and (best_score - second_score) >= 6:
            return best_chunk
        return self.browse()

    @api.model
    def _conversation_awaiting_qa_number(self, conversation):
        """True only when the conversation's most recent AI turn was itself a
        knowledge-driven answer (direct QA/MCQ or option-menu presentation) — the one
        context where a bare number like "2" plausibly means "answer to question/option
        2" rather than an unrelated quantity ("2 units") or a stray digit."""
        if not conversation:
            return False
        last_ai = conversation.message_ids.filtered(
            lambda m: m.author_type == "ai"
        ).sorted("id", reverse=True)[:1]
        action_taken = last_ai.action_taken or "" if last_ai else ""
        return action_taken.startswith("knowledge_direct:") or action_taken.startswith("knowledge_option:")

    @api.model
    def find_qa_match(self, query, company_id=None, min_score=5, team_id=None, conversation=None):
        """Match a customer question to a Q&A or MCQ knowledge chunk."""
        query = (query or "").strip()
        if not query:
            return self.browse()

        number = self._extract_question_number(query)
        if number:
            is_bare_number = bool(re.fullmatch(r"\d+", query))
            if not is_bare_number or self._conversation_awaiting_qa_number(conversation):
                by_number = self.find_qa_by_number(number, company_id=company_id, team_id=team_id)
                if by_number:
                    return by_number

        scored = self._rank_qa_candidates(query, company_id=company_id, team_id=team_id)
        return self._pick_confident_qa_match(scored, min_score=min_score, query=query)

    @api.model
    def find_best_match(self, query, company_id=None, min_score=3, team_id=None):
        """Return the single best chunk and its score if it meets min_score."""
        if self._looks_like_customer_question(query):
            qa_chunk = self.find_qa_match(
                query, company_id=company_id, min_score=min_score, team_id=team_id
            )
            if qa_chunk:
                return qa_chunk, 100

        tokens = self._tokenize_query(query)
        if not tokens:
            return self.browse(), 0

        domain = [
            ("document_id.active", "=", True),
            ("document_id.state", "=", "ready"),
            ("chunk_type", "in", ["text", "qa"]),
        ]
        domain += self._availability_domain(company_id=company_id, team_id=team_id)

        if len(tokens) == 1:
            domain.extend([
                "|",
                ("content", "ilike", tokens[0]),
                ("question_text", "ilike", tokens[0]),
            ])
            candidates = self.search(domain, limit=40)
        else:
            # Real crash bug, 2026-08-10 live behavioral check: same malformed-domain
            # bug as _rank_qa_candidates above (see its comment) - cap first, then
            # size the "|" prefix from the same capped list.
            capped_tokens = tokens[:12]
            or_domain = ["|"] * (len(capped_tokens) * 2 - 1)
            for token in capped_tokens:
                or_domain.extend([
                    ("content", "ilike", token),
                    ("question_text", "ilike", token),
                ])
            candidates = self.search(domain + or_domain, limit=80)

        if not candidates:
            return self.browse(), 0

        best_chunk = self.browse()
        best_score = 0
        for chunk in candidates:
            content_lower = (chunk.content or "").lower()
            name_lower = (chunk.name or "").lower()
            question_lower = (chunk.question_text or "").lower()
            if chunk.chunk_type == "qa":
                score = self._score_qa_chunk(chunk, tokens, query)
            else:
                score = sum(self._count_token_occurrences(content_lower, token) for token in tokens)
                # L7 fix, 2026-08-05 audit: same cap search_relevant already applies to
                # this exact raw-occurrence signal (see _MAX_KEYWORD_SCORE above) - a long
                # chunk with repeated tokens shouldn't out-rank a short, precisely on-topic
                # one purely on word count here either. Applied before the name/question
                # bonuses below, which are separate signals, not part of what's capped.
                score = min(score, self._MAX_KEYWORD_SCORE)
            score += sum(2 for token in tokens if token in name_lower)
            if chunk.chunk_type != "qa":
                score += sum(3 * self._count_token_occurrences(question_lower, token) for token in tokens)
                # Real bug, 2026-08-10 live behavioral check: "My order arrived damaged
                # and I'm really unhappy about it" was matched (and directly answered,
                # skipping the LLM entirely) by a short, unrelated "check your order
                # status / change shipping address" chunk whose content AND name both
                # just happened to repeat/contain the single word "order" - while the
                # genuinely relevant Returns & Refunds / Warranty chunks scored 0
                # because they use different vocabulary ("defective", "refund") for the
                # same topic. A chunk touching only ONE distinct query concept - across
                # content, name, and question_text combined - can no longer out-score
                # chunks that touch none, once the query has more than one real token.
                # Applied after every bonus above (not just raw content occurrences) so
                # a name/question match can't smuggle a single-concept chunk back above
                # zero. Narrow single/two-token queries are unaffected.
                distinct_matches = sum(
                    1 for token in tokens
                    if self._count_token_occurrences(content_lower, token) > 0
                    or token in name_lower
                    or self._count_token_occurrences(question_lower, token) > 0
                )
                if len(tokens) > 1 and distinct_matches < 2:
                    score = 0
            if score > best_score:
                best_score = score
                best_chunk = chunk

        if best_score < min_score:
            return self.browse(), best_score
        return best_chunk, best_score

    @api.model
    def _fts_scores(self, query, company_id=None, team_id=None, limit=500):
        """Return {chunk_id: ts_rank} via Postgres native full-text search.

        Catches paraphrases the ilike/token scorer misses (e.g. "how much to deliver"
        matching a chunk about "shipping cost") — no vector DB, no external API call,
        just the ``fts`` generated column set up in ``init()`` above.

        Builds the tsquery from this module's own ``_tokenize_query`` (OR-joined), not
        ``plainto_tsquery`` on the raw sentence: ``plainto_tsquery`` ANDs every non-stopword
        term together using *Postgres's* generic English stopword list, not this module's own
        (e.g. "put" isn't a Postgres stopword but is one of ours) — a real customer sentence
        like "what do I put my boxes in" became the query 'put' & 'box', which never matches
        content that only mentions "box", not "put". Reusing our own tokenizer keeps this
        consistent with every other scorer in this file and avoids that AND-of-everything trap.
        """
        tokens = self._tokenize_query(query)
        if not tokens:
            return {}
        # Raw SQL bypasses the ORM's write cache - a chunk created/updated moments earlier
        # in this same transaction wouldn't be visible here without an explicit flush first.
        self.env.flush_all()
        tsquery = " | ".join(tokens[:12])
        sql = """
            SELECT c.id, ts_rank(c.fts, to_tsquery('english', %(query)s)) AS rank
            FROM ai_callcenter_knowledge_chunk c
            JOIN ai_callcenter_knowledge_document d ON d.id = c.document_id
            WHERE d.active = true
              AND d.state = 'ready'
              AND c.chunk_type IN ('text', 'qa')
              AND c.fts @@ to_tsquery('english', %(query)s)
              AND (d.expiry_date IS NULL OR d.expiry_date >= %(today)s)
        """
        # L5 fix, 2026-08-05 audit: bind the same Python-computed "today"
        # (fields.Date.context_today, matching _availability_domain's ORM-path check)
        # instead of the DB server's own CURRENT_DATE - the two could disagree by up to a
        # day right at a document's expiry boundary depending on timezone config. Passing
        # one shared value structurally prevents this drift going forward, not just today.
        params = {"query": tsquery, "limit": limit, "today": fields.Date.context_today(self)}
        if company_id:
            sql += " AND (d.company_id IS NULL OR d.company_id = %(company_id)s)"
            params["company_id"] = company_id
        if team_id:
            sql += " AND (d.team_id IS NULL OR d.team_id = %(team_id)s)"
            params["team_id"] = team_id
        sql += " ORDER BY rank DESC LIMIT %(limit)s"
        self.env.cr.execute(sql, params)
        return {row[0]: row[1] for row in self.env.cr.fetchall()}

    @api.model
    def search_relevant(self, query, limit=8, company_id=None, team_id=None):
        """Return the best-matching knowledge sections for a customer question.

        Combines three free signals, each additive, none requiring a vector DB or a
        separate API key: keyword/ilike score, Postgres full-text ``ts_rank``, and (only
        when an embedding provider is separately configured, off by default) semantic
        cosine similarity. A chunk sharing no literal words with the query can still
        surface via full-text search or semantic similarity alone.
        """
        tokens = self._tokenize_query(query)

        domain = [
            ("document_id.active", "=", True),
            ("document_id.state", "=", "ready"),
            ("chunk_type", "in", ["text", "qa"]),
        ]
        domain += self._availability_domain(company_id=company_id, team_id=team_id)

        # chunk_id -> [keyword_score, semantic_similarity, fts_rank, chunk]
        scored = {}

        if tokens:
            if len(tokens) == 1:
                kw_domain = domain + [
                    "|",
                    ("content", "ilike", tokens[0]),
                    ("question_text", "ilike", tokens[0]),
                ]
                candidates = self.search(kw_domain, limit=limit * 5)
            else:
                # Real crash bug, 2026-08-10 live behavioral check: same
                # malformed-domain bug as _rank_qa_candidates (see its comment) - cap
                # first, then size the "|" prefix from the same capped list.
                capped_tokens = tokens[:12]
                or_domain = ["|"] * (len(capped_tokens) * 2 - 1)
                for token in capped_tokens:
                    or_domain.extend([
                        ("content", "ilike", token),
                        ("question_text", "ilike", token),
                    ])
                candidates = self.search(domain + or_domain, limit=80)

            for chunk in candidates:
                if chunk.chunk_type == "qa":
                    kw_score = self._score_qa_chunk(chunk, tokens, query)
                else:
                    content_lower = (chunk.content or "").lower()
                    kw_score = sum(self._count_token_occurrences(content_lower, token) for token in tokens)
                    # Cap the raw occurrence count so a long chunk with repeated tokens
                    # can't out-rank a short, precisely on-topic one purely on word
                    # count — embedding similarity (row[1]) and fts rank (row[2]) below
                    # are both bounded/small by comparison, this signal must be too.
                    kw_score = min(kw_score, self._MAX_KEYWORD_SCORE)
                if kw_score:
                    scored[chunk.id] = [kw_score, 0.0, 0.0, chunk]

        fts_scores = self._fts_scores(query, company_id=company_id, team_id=team_id)
        if fts_scores:
            missing_ids = [cid for cid in fts_scores if cid not in scored]
            chunks_by_id = {c.id: c for c in self.browse(missing_ids).exists()} if missing_ids else {}
            for chunk_id, rank in fts_scores.items():
                if chunk_id in scored:
                    scored[chunk_id][2] = rank
                elif chunk_id in chunks_by_id:
                    scored[chunk_id] = [0, 0.0, rank, chunks_by_id[chunk_id]]

        query_embedding = self._generate_embedding(query)
        if query_embedding:
            # Real gap, 2026-08-05 audit (M5): a chunk embedded under a stale/different
            # provider or model (e.g. switched outside the Settings UI - direct
            # ir.config_parameter write, data import) was blended into ranking purely
            # because its vector happened to match today's dimension. The Settings-save
            # backfill (res_config_settings.py) re-embeds stale chunks, but that's the
            # only enforcement point - the query path itself had no guard. Skip any
            # chunk whose stored embedding_model doesn't match what's configured now.
            current_model = (self._get_embedding_config() or {}).get("model")
            # Bounded pool so a large knowledge base still stays cheap in pure Python.
            for chunk in self.search(domain + [("embedding", "!=", False)], limit=500):
                if current_model and chunk.embedding_model != current_model:
                    continue
                try:
                    vector = json.loads(chunk.embedding)
                except ValueError:
                    continue
                similarity = self._cosine_similarity(query_embedding, vector)
                if similarity <= 0:
                    continue
                if chunk.id in scored:
                    scored[chunk.id][1] = similarity
                else:
                    scored[chunk.id] = [0, similarity, 0.0, chunk]

        if not scored:
            return self.browse()

        ranked = sorted(
            scored.values(),
            key=lambda row: (-(row[0] + row[1] * 100 + row[2] * 60), row[3].id),
        )
        return self.browse([row[3].id for row in ranked[:limit]])


apply_method_logging(AICallcenterKnowledgeChunk)
