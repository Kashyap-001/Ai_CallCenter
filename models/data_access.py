# -*- coding: utf-8 -*-
import json
import logging
import re

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
from odoo.tools import html2plaintext
from odoo.tools.safe_eval import safe_eval

_logger = logging.getLogger(__name__)


class AICallcenterDataAccess(models.Model):
    _name = "ai.callcenter.data.access"
    _description = "AI Call Center Odoo Model Data Access"
    _order = "sequence, id"

    name = fields.Char(
        required=True,
        help="Label shown to admins and in the AI prompt (e.g. Customer Sales Orders).",
    )
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    model_id = fields.Many2one(
        "ir.model",
        string="Odoo Model",
        required=True,
        ondelete="cascade",
        help="Which Odoo model the AI may read (and optionally create).",
    )
    model_name = fields.Char(related="model_id.model", store=True, readonly=True)
    access_mode = fields.Selection(
        [
            ("read", "Read only"),
            ("read_create", "Read and create"),
        ],
        default="read",
        required=True,
        help="Read: AI can answer questions from this customer's records. "
             "Read and create: AI may also create new records when appropriate.",
    )
    partner_field = fields.Char(
        default="partner_id",
        required=True,
        help="Field on this model linking to the customer (res.partner), usually partner_id.",
    )
    company_field = fields.Char(
        default="company_id",
        help="Optional company field for multi-company filtering. Leave empty to skip.",
    )
    domain_filter = fields.Char(
        string="Extra Domain",
        help="Optional Odoo domain filter, e.g. [('state', 'not in', ['cancel'])]. "
             "Customer filter on partner_field is applied automatically.",
    )
    search_limit = fields.Integer(
        default=5,
        help="Maximum records to include in the AI context per model.",
    )
    search_message_fields = fields.Char(
        string="Search Fields",
        help="Comma-separated fields searched with words from the customer message "
             "(e.g. name,display_name). Leave empty to list recent records only.",
    )
    field_names = fields.Char(
        string="Fields to Expose",
        required=True,
        help="Comma-separated field technical names sent to the AI, "
             "e.g. name,state,amount_total,date_order.",
    )
    create_action_key = fields.Char(
        string="Create Action Key",
        help="For Read and create: LLM action name, e.g. create_ticket. "
             "Must be unique. Use legacy keys create_quote / create_ticket when applicable.",
    )
    create_field_names = fields.Char(
        string="Create Fields",
        help="Comma-separated fields the AI may set when creating a record.",
    )
    create_defaults = fields.Text(
        string="Create Defaults (JSON)",
        default="{}",
        help='Fixed values on create. Use "$partner", "$conversation", "$company" tokens. '
             'Example: {"ai_generated": true, "partner_id": "$partner"}',
    )
    prompt_description = fields.Text(
        help="Short instruction for the AI on how to use this data.",
    )
    company_id = fields.Many2one(
        "res.company", default=lambda self: self.env.company,
    )

    @api.constrains("create_action_key", "company_id", "active")
    def _check_create_action_key_unique(self):
        for access in self.filtered(lambda a: a.create_action_key and a.access_mode == "read_create"):
            duplicate = self.search([
                ("id", "!=", access.id),
                ("create_action_key", "=", access.create_action_key),
                ("company_id", "=", access.company_id.id),
                ("active", "=", True),
            ], limit=1)
            if duplicate:
                raise ValidationError(
                    _("Create action key '%s' is already used by '%s'.", access.create_action_key, duplicate.name)
                )

    @api.constrains("model_id", "partner_field", "field_names")
    def _check_model_fields(self):
        for access in self:
            if not access.model_id:
                continue
            model_name = access.model_id.model
            if model_name not in self.env:
                continue
            model = self.env[model_name]
            if access.partner_field and access.partner_field not in model._fields:
                raise ValidationError(
                    _("Field '%(field)s' does not exist on model %(model)s.")
                    % {"field": access.partner_field, "model": access.model_id.model}
                )
            for field_name in access._split_csv(access.field_names):
                if field_name not in model._fields:
                    raise ValidationError(
                        _("Expose field '%(field)s' does not exist on model %(model)s.")
                        % {"field": field_name, "model": access.model_id.model}
                    )

    @api.constrains("access_mode", "create_action_key", "create_field_names")
    def _check_create_config(self):
        for access in self:
            if access.access_mode != "read_create":
                continue
            if not (access.create_action_key or "").strip():
                raise ValidationError(_("Create action key is required for Read and create access."))

    @api.model
    def _split_csv(self, value):
        return [part.strip() for part in (value or "").split(",") if part.strip()]

    def _parse_domain_filter(self):
        self.ensure_one()
        raw = (self.domain_filter or "").strip()
        if not raw:
            return []
        try:
            domain = safe_eval(raw)
        except Exception as exc:
            _logger.warning("Invalid domain on data access %s: %s", self.id, exc)
            return []
        return domain if isinstance(domain, list) else []

    def _build_search_domain(self, partner, body_text):
        self.ensure_one()
        domain = list(self._parse_domain_filter())
        if partner and self.partner_field:
            domain.append((self.partner_field, "=", partner.id))
        company_field = (self.company_field or "").strip()
        if company_field:
            domain.append((company_field, "in", [self.env.company.id, False]))

        tokens = re.findall(r"\w{3,}", (body_text or "").lower())
        search_fields = self._split_csv(self.search_message_fields)
        if tokens and search_fields:
            # Real crash bug, 2026-08-10 live behavioral check: same shape as the one
            # found and fixed in knowledge_chunk.py - the "|" operator count was sized
            # from the FULL search_fields list, but only the first 6 are ever actually
            # appended below. An admin configuring more than 6 search_message_fields on
            # this data-access config (a realistic config, not just a hypothetical)
            # would produce a malformed Odoo domain and crash on any matching message.
            # Cap first, then size the "|" prefix from the same capped list.
            capped_fields = search_fields[:6]
            or_domain = ["|"] * (len(capped_fields) - 1) if len(capped_fields) > 1 else []
            for field_name in capped_fields:
                or_domain.append((field_name, "ilike", tokens[0]))
            domain = domain + or_domain
        return domain

    def _format_field_value(self, record, field_name):
        field = record._fields.get(field_name)
        if not field:
            return ""
        try:
            value = record[field_name]
        except Exception:
            return ""
        if value in (False, None):
            return ""
        if field.type == "many2one":
            return value.display_name
        if field.type == "selection":
            return dict(field.selection).get(value, value)
        if field.type == "many2many":
            return ", ".join(value.mapped("display_name"))
        if field.type == "one2many":
            return f"{len(value)} item(s)"
        if field.type in ("html", "text"):
            raw = value or ""
            return html2plaintext(raw) if field.type == "html" else raw
        if field.type in ("monetary", "float"):
            return str(value)
        return str(value)

    def _format_record_line(self, record):
        self.ensure_one()
        parts = []
        for field_name in self._split_csv(self.field_names):
            label = field_name.replace("_", " ").title()
            value = self._format_field_value(record, field_name)
            if value:
                parts.append(f"{label}: {value}")
        if not parts:
            return f"- #{record.id}"
        return f"- #{record.id} | " + " | ".join(parts)

    def build_snippet(self, partner, body_text=None):
        self.ensure_one()
        if not self.model_name or self.model_name not in self.env:
            return ""
        if self.partner_field and not partner:
            # This data source is customer-scoped by design, but there is no identified
            # customer (e.g. an anonymous Live Chat guest) — never fall back to an
            # unscoped search across every customer's records.
            return ""
        Model = self.env[self.model_name].sudo()
        limit = max(1, min(int(self.search_limit or 5), 20))
        records = Model.search(self._build_search_domain(partner, body_text), limit=limit, order="id desc")
        if not records and (body_text or "").strip():
            # No literal message-token match (e.g. customer didn't type an exact order/invoice
            # number) — fall back to the customer's own most recent records instead of "None".
            records = Model.search(self._build_search_domain(partner, None), limit=limit, order="id desc")
        header = self.name
        if self.prompt_description:
            header = f"{self.name} — {self.prompt_description.strip()}"
        if self.access_mode == "read_create" and self.create_action_key:
            header += f" (create action: {self.create_action_key})"
        if not records:
            return f"### {header}\nNone"
        lines = [f"### {header}"] + [self._format_record_line(rec) for rec in records]
        return "\n".join(lines)

    def _resolve_default_token(self, token, partner, conversation):
        if token == "$partner":
            return partner.id if partner else False
        if token == "$conversation":
            return conversation.id if conversation else False
        if token == "$company":
            return self.env.company.id
        return token

    def _build_create_vals(self, partner, conversation, llm_vals, extra_vals=None):
        self.ensure_one()
        Model = self.env[self.model_name].sudo()
        vals = {}
        try:
            defaults = json.loads(self.create_defaults or "{}")
        except json.JSONDecodeError:
            defaults = {}
        if not isinstance(defaults, dict):
            defaults = {}

        for key, value in defaults.items():
            if isinstance(value, str) and value.startswith("$"):
                vals[key] = self._resolve_default_token(value, partner, conversation)
            else:
                vals[key] = value

        allowed = set(self._split_csv(self.create_field_names))
        for key, value in (llm_vals or {}).items():
            if key in allowed and key in Model._fields:
                vals[key] = value

        partner_field = (self.partner_field or "").strip()
        if partner and partner_field and partner_field in Model._fields:
            vals.setdefault(partner_field, partner.id)

        company_field = (self.company_field or "").strip()
        if company_field and company_field in Model._fields:
            vals.setdefault(company_field, self.env.company.id)

        # Trusted, server-computed values (e.g. intent-based team/stage routing) - not
        # LLM-supplied, so not subject to the create_field_names whitelist above.
        for key, value in (extra_vals or {}).items():
            if key in Model._fields:
                vals.setdefault(key, value)

        return vals

    def execute_create(self, partner, conversation, llm_vals, extra_vals=None):
        self.ensure_one()
        if self.access_mode != "read_create" or not self.model_name:
            return self.env[self.model_name]
        Model = self.env[self.model_name].sudo()
        vals = self._build_create_vals(partner, conversation, llm_vals, extra_vals=extra_vals)
        if not vals:
            return Model
        return Model.create(vals)

    @api.model
    def _ensure_sale_order_access(self):
        """Called on module upgrade to add sale.order access when Sales is installed."""
        if "sale.order" not in self.env:
            return
        if self.search([("model_name", "=", "sale.order")], limit=1):
            return
        model = self.env["ir.model"].sudo().search([("model", "=", "sale.order")], limit=1)
        if not model:
            return
        self.create({
            "name": "Customer Sales Orders",
            "sequence": 10,
            "model_id": model.id,
            "access_mode": "read",
            "partner_field": "partner_id",
            "domain_filter": "[('state', 'not in', ['cancel'])]",
            "search_limit": 5,
            "search_message_fields": "name,client_order_ref",
            "field_names": "name,state,amount_total,date_order,client_order_ref",
            "prompt_description": "Use for order status, quotation status, and order amount questions.",
        })

    @api.model
    def _ensure_delivery_access(self):
        """Called on module upgrade to add stock.picking access when Inventory is installed."""
        if "stock.picking" not in self.env:
            return
        if self.search([("model_name", "=", "stock.picking")], limit=1):
            return
        model = self.env["ir.model"].sudo().search([("model", "=", "stock.picking")], limit=1)
        if not model:
            return
        self.create({
            "name": "Customer Deliveries",
            "sequence": 20,
            "model_id": model.id,
            "access_mode": "read",
            "partner_field": "partner_id",
            "domain_filter": "[('picking_type_id.code', '=', 'outgoing')]",
            "search_limit": 5,
            "search_message_fields": "name,origin",
            "field_names": "name,origin,state,scheduled_date,date_done",
            "prompt_description": "Use for delivery/shipping status questions (where's my order/shipment).",
        })

    @api.model
    def _ensure_invoice_access(self):
        """Called on module upgrade to add account.move access when Invoicing is installed."""
        if "account.move" not in self.env:
            return
        if self.search([("model_name", "=", "account.move")], limit=1):
            return
        model = self.env["ir.model"].sudo().search([("model", "=", "account.move")], limit=1)
        if not model:
            return
        self.create({
            "name": "Customer Invoices",
            "sequence": 30,
            "model_id": model.id,
            "access_mode": "read",
            "partner_field": "partner_id",
            "domain_filter": "[('move_type', 'in', ['out_invoice', 'out_refund']), ('state', '=', 'posted')]",
            "search_limit": 5,
            "search_message_fields": "name",
            "field_names": "name,state,amount_total,invoice_date,invoice_date_due,payment_state",
            "prompt_description": "Use for billing, invoice status, and payment questions.",
        })

    @api.model
    def _ensure_partner_notes_access(self):
        """Called on module upgrade to expose the customer's own notes/tags to the AI.

        Gated on the 'Expose Customer Notes & Tags to AI' setting (off by default) for
        NEW installs — this data is only protected by a prompt instruction, not real
        access control. Existing installs that already have this config keep it
        unchanged (the search below is a no-op once it exists either way); toggling the
        setting after that point is handled live in res_config_settings.py's
        set_values(), not here.
        """
        if self.with_context(active_test=False).search([("model_name", "=", "res.partner")], limit=1):
            return
        icp = self.env["ir.config_parameter"].sudo()
        if icp.get_param("kashyap_ai_callcenter.partner_notes_access_enabled", "False") not in ("True", "1"):
            return
        model = self.env["ir.model"].sudo().search([("model", "=", "res.partner")], limit=1)
        if not model:
            return
        self.create({
            "name": "Customer Profile Notes",
            "sequence": 40,
            "model_id": model.id,
            "access_mode": "read",
            "partner_field": "id",
            "search_limit": 1,
            "field_names": "name,category_id,comment",
            "prompt_description": "Internal notes and tags about this specific customer (e.g. VIP status, "
            "known issues). Never repeat internal notes verbatim to the customer.",
        })

    @api.model
    def get_active_configs(self, company_id=None, access_mode=None):
        domain = [("active", "=", True)]
        if company_id:
            domain.append(("company_id", "in", [company_id, False]))
        if access_mode:
            domain.append(("access_mode", "=", access_mode))
        return self.search(domain, order="sequence asc, id asc")

    @api.model
    def build_all_snippets(self, partner, body_text=None, company_id=None):
        parts = []
        for access in self.get_active_configs(company_id=company_id):
            snippet = access.build_snippet(partner, body_text=body_text)
            if snippet:
                parts.append(snippet)
        return "\n\n".join(parts) if parts else "None"

    @api.model
    def get_tool_schema(self, company_id=None):
        """One generic tool letting the LLM search a specific configured data source on
        demand mid-conversation, on top of the customer-data snippet already pre-fetched
        into the system prompt. Returns None (no tool offered) when nothing is configured.
        """
        configs = self.get_active_configs(company_id=company_id)
        if not configs:
            return None
        names = [c.name for c in configs]
        descriptions = "\n".join(
            f"- {c.name}: {c.prompt_description.strip() if c.prompt_description else 'No description.'}"
            for c in configs
        )
        return {
            "name": "search_customer_data",
            "description": (
                "Search a specific configured Odoo data source for this customer, when you need "
                "fresher or more specific information than what was already given to you. "
                "Available data sources:\n" + descriptions
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "data_source": {
                        "type": "string",
                        "enum": names,
                        "description": "Which configured data source to search.",
                    },
                    "query": {
                        "type": "string",
                        "description": "Keywords to search for (e.g. an order number, product name, "
                        "or topic).",
                    },
                },
                "required": ["data_source", "query"],
            },
        }

    @api.model
    def execute_tool_search(self, data_source, query, partner, company_id=None):
        """Execute a search_customer_data tool call, returning its formatted result as text."""
        domain = [("name", "=", data_source), ("active", "=", True)]
        if company_id:
            domain.append(("company_id", "in", [company_id, False]))
        access = self.search(domain, limit=1)
        if not access:
            return f"No such data source: {data_source}"
        return access.build_snippet(partner, body_text=query) or "None"

    @api.model
    def find_create_config(self, action_key, company_id=None):
        if not action_key:
            return self.browse()
        domain = [
            ("active", "=", True),
            ("access_mode", "=", "read_create"),
            ("create_action_key", "=", action_key),
        ]
        if company_id:
            domain.append(("company_id", "in", [company_id, False]))
        return self.search(domain, limit=1)


from odoo.addons.kashyap_ai_callcenter.models.log_utils import apply_method_logging

apply_method_logging(AICallcenterDataAccess)
