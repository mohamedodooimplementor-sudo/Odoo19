# -*- coding: utf-8 -*-
import logging

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, float_is_zero

_logger = logging.getLogger(__name__)


class AccountMove(models.Model):
    _inherit = "account.move"

    insurance_sale_order_id = fields.Many2one(
        "sale.order", string="Related Sales Order (Insurance)", copy=False
    )
    insurance_invoice_role = fields.Selection(
        [
            ("patient", "Patient / Customer Invoice"),
            ("insurance", "Insurance Company Invoice"),
        ],
        string="Insurance Invoice Role",
        copy=False,
    )
    insurance_claim_line_ids = fields.One2many(
        "insurance.claim.line", "move_id", string="Insurance Claim Collections"
    )
    insurance_claim_count = fields.Integer(compute="_compute_insurance_claim_count")

    @api.depends("insurance_claim_line_ids")
    def _compute_insurance_claim_count(self):
        for rec in self:
            # sudo(): claims are only visible to Insurance users, but every
            # accountant opens invoices - the count must not raise.
            rec.insurance_claim_count = len(rec.sudo().insurance_claim_line_ids.claim_id)

    def action_view_insurance_claim(self):
        self.ensure_one()
        claims = self.insurance_claim_line_ids.claim_id
        return {
            "type": "ir.actions.act_window",
            "name": "Insurance Claim",
            "res_model": "insurance.claim",
            "view_mode": "list,form",
            "domain": [("id", "in", claims.ids)],
        }

    def action_view_insurance_sibling_invoice(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": "Insurance Sibling Invoice",
            "res_model": "account.move",
            "view_mode": "form",
            "res_id": self.insurance_sibling_invoice_id.id,
        }

    def action_view_insurance_sale_order(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": "Sales Order",
            "res_model": "sale.order",
            "view_mode": "form",
            "res_id": self.insurance_sale_order_id.id,
        }

    # ------------------------------------------------------------------
    # Two-real-invoices insurance billing cycle
    # ------------------------------------------------------------------
    # An earlier version of this tried to keep ONE combined invoice and
    # split its own receivable line between the customer and the insurance
    # company - impossible in Odoo, since account.move.line.partner_id on
    # an out_invoice is a compute+inverse+store field mirroring the
    # invoice's own header partner_id; no line on a single invoice can
    # belong to a different partner than the invoice itself.
    #
    # So instead: the "Insurance Company" field below can be set on a
    # draft customer invoice (only meaningful when it originates from an
    # insured sale order). On posting, *before* super().action_post()
    # runs (draft, fully mutable), a second real invoice is created -
    # partner = the insurance company - carrying only the insurance-covered
    # share of each covered line (per that line's own coverage ratio, so a
    # partially-invoiced order is split by the same ratio every time it's
    # invoiced again). The original invoice's own lines are shrunk down to
    # just the customer's remaining share. Both invoices are then posted
    # together. Each is now a completely ordinary, standalone invoice - it
    # shows up correctly in every native Odoo report (Aged Receivable,
    # Partner Ledger, Follow-up, the partner's own "Invoiced" stat) for its
    # own partner, with no separate reclassification entry needed.
    insurance_company_id = fields.Many2one(
        "res.partner",
        string="Insurance Company",
        help="Set (usually pre-filled from the Sales Order) to bill the "
        "insurance-covered share of this invoice to the insurance company "
        "as a separate invoice, generated automatically on posting.",
    )
    insurance_patient_id = fields.Many2one(
        "res.partner",
        string="Patient / Customer",
        copy=False,
        readonly=True,
        help="Set on the insurance company's own invoice to show which "
        "customer/patient this share was generated for.",
    )
    insurance_sibling_invoice_id = fields.Many2one(
        "account.move",
        string="Insurance Sibling Invoice",
        copy=False,
        readonly=True,
        help="The other invoice of the pair created from the same order: "
        "the patient's own invoice links here to the insurance company's "
        "invoice, and vice versa.",
    )
    insurance_single_split = fields.Boolean(
        string="Single Invoice (split receivable)", copy=False, readonly=True,
        help="The invoice carries two receivable lines: the customer's share "
        "and the insurance company's share.",
    )
    insurance_claim_partner_id = fields.Many2one(
        "res.partner",
        string="Insurance Company (claimable)",
        compute="_compute_insurance_claim_partner",
        store=True,
        help="The insurance company that owes the insurance share of this "
        "document: the partner of the insurance company's own invoice / "
        "transfer entry, or the insurance company on a single (split) invoice.",
    )
    insurance_amount_residual = fields.Monetary(
        string="Insurance Amount Due",
        currency_field="company_currency_id",
        compute="_compute_insurance_amount_residual",
        store=True,
        help="Open amount on the insurance company's receivable line.",
    )
    insurance_patient_share_info = fields.Char(string="Patient Share", compute="_compute_insurance_share_info")
    insurance_company_share_info = fields.Char(string="Insurance Share", compute="_compute_insurance_share_info")
    insurance_patient_share_paid = fields.Boolean(compute="_compute_insurance_share_info")
    insurance_company_share_paid = fields.Boolean(compute="_compute_insurance_share_info")
    insurance_rejection_entry = fields.Boolean(copy=False, readonly=True)
    insurance_split_done = fields.Boolean(
        string="Insurance Split Applied", copy=False, default=False
    )
    insurance_customer_product_line_ids = fields.Many2many(
        "sale.order.line",
        compute="_compute_insurance_customer_product_lines",
        string="Customer Products",
        help=(
            "Products from the originating customer sales order. These are "
            "informational insurance coverage lines only and are not invoice lines."
        ),
    )

    @api.depends("insurance_invoice_role", "insurance_single_split", "partner_id", "insurance_company_id")
    def _compute_insurance_claim_partner(self):
        for move in self:
            if move.insurance_invoice_role == "insurance":
                move.insurance_claim_partner_id = move.partner_id
            elif move.insurance_single_split:
                move.insurance_claim_partner_id = move.insurance_company_id
            else:
                move.insurance_claim_partner_id = False

    def _insurance_receivable_lines(self):
        """Receivable line(s) owed by the insurance company: all of them on
        the insurer's own invoice / transfer entry, only the insurer's line
        on a single (split) invoice."""
        self.ensure_one()
        lines = self.line_ids.filtered(lambda l: l.account_id.account_type == "asset_receivable")
        if self.insurance_single_split:
            lines = lines.filtered(
                lambda l: l.partner_id.commercial_partner_id == self.insurance_company_id.commercial_partner_id
            )
        return lines

    @api.depends(
        "insurance_claim_partner_id", "insurance_single_split", "insurance_company_id",
        "line_ids.amount_residual", "line_ids.account_id", "line_ids.partner_id",
    )
    def _compute_insurance_amount_residual(self):
        for move in self:
            if not move.insurance_claim_partner_id:
                move.insurance_amount_residual = 0.0
            else:
                move.insurance_amount_residual = sum(move._insurance_receivable_lines().mapped("amount_residual"))

    @api.depends("insurance_single_split", "line_ids.balance", "line_ids.amount_residual", "line_ids.partner_id")
    def _compute_insurance_share_info(self):
        for move in self:
            move.insurance_patient_share_info = False
            move.insurance_company_share_info = False
            move.insurance_patient_share_paid = False
            move.insurance_company_share_paid = False
            if not move.insurance_single_split:
                continue
            recv = move.line_ids.filtered(lambda l: l.account_id.account_type == "asset_receivable")
            insurer_lines = move._insurance_receivable_lines()
            symbol = move.company_currency_id.symbol or ""

            def fmt(title, lines):
                share = sum(lines.mapped("balance"))
                balance = sum(lines.mapped("amount_residual"))
                return "%s  |  Share: %s %s, Paid: %s %s, Balance: %s %s" % (
                    title, f"{share:,.2f}", symbol, f"{share - balance:,.2f}", symbol, f"{balance:,.2f}", symbol,
                )

            move.insurance_patient_share_info = fmt("PATIENT SHARE", recv - insurer_lines)
            move.insurance_company_share_info = fmt("INSURANCE SHARE", insurer_lines)
            patient_lines = recv - insurer_lines
            move.insurance_patient_share_paid = bool(patient_lines) and sum(patient_lines.mapped("amount_residual")) < 0.005
            move.insurance_company_share_paid = bool(insurer_lines) and sum(insurer_lines.mapped("amount_residual")) < 0.005

    @api.depends("insurance_sale_order_id", "insurance_invoice_role")
    def _compute_insurance_customer_product_lines(self):
        for move in self:
            if move.insurance_invoice_role == "insurance" and move.insurance_sale_order_id:
                move.insurance_customer_product_line_ids = move.insurance_sale_order_id.sudo().order_line.filtered(
                    lambda line: not line.display_type and line.product_id and line.product_uom_qty
                )
            else:
                move.insurance_customer_product_line_ids = [(5, 0, 0)]

    def action_post(self):
        # Split *before* posting (draft, fully mutable) - see class comment
        # above for why a second real invoice, not a same-invoice split.
        to_split = self.filtered(
            lambda m: m.state == "draft"
            and m.move_type == "out_invoice"
            and m.insurance_sale_order_id
            and m.insurance_company_id
            and not m.insurance_split_done
            and m.insurance_invoice_role != "insurance"
        )
        single = to_split.filtered(lambda m: m.company_id.insurance_single_invoice)
        siblings = self.env["account.move"]
        for move in to_split - single:
            sibling = move._create_insurance_sibling_invoice()
            if sibling:
                siblings |= sibling

        # Single Invoice Mode: ONE invoice with two receivable lines.
        shares = {move: move._insurance_gross_share() for move in single}

        others = self - single
        res = super(AccountMove, others).action_post() if others else True
        if siblings:
            # Recurses into this same override, but siblings all have
            # insurance_invoice_role == "insurance" so the filter above
            # skips them and they just get posted normally.
            siblings.action_post()
        for move, amount in shares.items():
            move._post_single_invoice(amount)
        return res

    # ------------------------------------------------------------------
    # Single Invoice Mode
    # ------------------------------------------------------------------
    def _post_single_invoice(self, amount):
        """Post this invoice with the insurance share split into its own
        receivable line (partner = insurance company). If Odoo does not accept
        that on this version, fall back to a transfer entry so the books stay
        right, and say so in the chatter."""
        self.ensure_one()
        base_post = super(AccountMove, self).action_post
        if not amount:
            return base_post()
        try:
            with self.env.cr.savepoint():
                base_post()
                # Odoo regenerates the receivable lines while posting, so the
                # split is applied AFTER the post.
                self._split_posted_receivable(amount)
                self._check_split_in_place(amount)
            return True
        except Exception as error:  # noqa: BLE001 - fall back, never lose the invoice
            _logger.warning("Single invoice split failed for %s, using transfer entry: %s", self.id, error)
            self.env.invalidate_all()
            base_post()
            self._create_insurance_transfer_entry(amount)
            self.message_post(
                body="The insurance share could not be split inside this invoice (%s); it was moved to the "
                "insurance company with a journal entry instead." % error
            )
            return True

    def _split_posted_receivable(self, amount):
        """Split the receivable line of an already posted invoice. The move
        is put back to draft for the edit with SQL (no Odoo post/draft
        logic runs, so nothing is regenerated, no sequence or hash changes)
        and flipped back to posted straight after."""
        self.ensure_one()
        self.env.flush_all()
        cr = self.env.cr
        cr.execute("UPDATE account_move SET state = 'draft' WHERE id = %s", (self.id,))
        cr.execute("UPDATE account_move_line SET parent_state = 'draft' WHERE move_id = %s", (self.id,))
        self.env.invalidate_all()
        try:
            self._split_receivable_in_place(amount)
            self.env.flush_all()
        finally:
            cr.execute("UPDATE account_move SET state = 'posted' WHERE id = %s", (self.id,))
            cr.execute("UPDATE account_move_line SET parent_state = 'posted' WHERE move_id = %s", (self.id,))
            self.env.invalidate_all()
        for line in self.line_ids.filtered(lambda l: l.account_id.account_type == "asset_receivable"):
            if abs(line.amount_residual - line.balance) > 0.005 and not line.matched_debit_ids and not line.matched_credit_ids:
                cr.execute(
                    "UPDATE account_move_line SET amount_residual = balance, amount_residual_currency = amount_currency WHERE id = %s",
                    (line.id,),
                )
        self.env.invalidate_all()

    def _split_receivable_in_place(self, amount):
        self.ensure_one()
        recv = self.line_ids.filtered(lambda l: l.account_id.account_type == "asset_receivable")
        if len(recv) != 1:
            raise UserError("Split receivable needs exactly one receivable line (no installments).")
        company, currency = self.company_id, self.currency_id
        date = self.invoice_date or fields.Date.context_today(self)
        amount_company = currency._convert(amount, company.currency_id, company, date)
        multi = currency != company.currency_id
        ctx = {"skip_invoice_sync": True, "check_move_validity": False}
        line = recv.with_context(**ctx)
        vals = {"debit": recv.debit - amount_company, "credit": 0.0}
        if multi:
            vals["amount_currency"] = recv.amount_currency - amount
        line.write(vals)
        new_vals = {
            "move_id": self.id,
            "display_type": "payment_term",
            "name": "Insurance Share",
            "account_id": recv.account_id.id,
            "partner_id": self.insurance_company_id.id,
            "debit": amount_company,
            "credit": 0.0,
            "date_maturity": recv.date_maturity,
        }
        if multi:
            new_vals.update({"currency_id": currency.id, "amount_currency": amount})
        self.env["account.move.line"].with_context(**ctx).create(new_vals)
        self.write(
            {
                "insurance_single_split": True,
                "insurance_invoice_role": "patient",
                "insurance_split_done": True,
                "insurance_patient_id": self.partner_id.id,
            }
        )

    def _check_split_in_place(self, amount):
        self.ensure_one()
        recv = self.line_ids.filtered(lambda l: l.account_id.account_type == "asset_receivable")
        insurer = self.insurance_company_id.commercial_partner_id
        ins_line = recv.filtered(lambda l: l.name == "Insurance Share")
        if len(recv) != 2 or len(ins_line) != 1:
            raise UserError("Odoo regenerated the receivable lines: expected 2, found %s." % len(recv))
        if ins_line.partner_id.commercial_partner_id != insurer:
            # partner is recomputed from the invoice header; force it once.
            self.env.cr.execute(
                "UPDATE account_move_line SET partner_id = %s WHERE id = %s", (self.insurance_company_id.id, ins_line.id)
            )
            ins_line.invalidate_recordset(["partner_id"])
            if ins_line.partner_id.commercial_partner_id != insurer:
                raise UserError("Could not set the insurance company on the insurance receivable line.")
        if abs(sum(self.line_ids.mapped("balance"))) > 0.005:
            raise UserError("The split left the invoice unbalanced.")
        company = self.company_id
        expected = self.currency_id._convert(
            amount, company.currency_id, company, self.invoice_date or fields.Date.context_today(self)
        )
        if abs(ins_line.balance - expected) > 0.01:
            raise UserError("Insurance receivable line has an unexpected amount.")
        self.modified(["insurance_single_split", "line_ids"])

    def _insurance_gross_share(self):
        """Insurance-covered share of this draft invoice, taxes included,
        using each line's own coverage ratio (same ratio logic as the
        two-invoice mode)."""
        self.ensure_one()
        precision = self.currency_id.rounding
        total = 0.0
        for line in self.invoice_line_ids:
            sale_line = line.sudo().sale_line_ids[:1]
            if not sale_line or float_is_zero(sale_line.price_subtotal, precision_rounding=precision):
                continue
            ratio = max(0.0, min(1.0, sale_line.insurance_amount / sale_line.price_subtotal))
            total += line.price_total * ratio
        return self.currency_id.round(total)

    def _insurance_transfer_journal(self):
        self.ensure_one()
        company = self.company_id
        journal = company.insurance_transfer_journal_id or self.env["account.journal"].search(
            [("type", "=", "general"), ("company_id", "=", company.id)], limit=1
        )
        if not journal:
            raise UserError(
                "Single Invoice Mode needs a Miscellaneous journal. Create one in Accounting > "
                "Configuration > Journals or pick it in Insurance > Configuration > Settings."
            )
        return journal

    def _create_insurance_transfer_entry(self, amount):
        """Move ``amount`` from the customer's receivable to the insurance
        company's receivable (journal entry), and reconcile the customer side
        with this invoice, so the invoice only keeps the customer's share."""
        self.ensure_one()
        receivable = self.line_ids.filtered(
            lambda l: l.account_id.account_type == "asset_receivable" and not l.reconciled
        )
        if not receivable:
            return self.env["account.move"]
        account = receivable[0].account_id
        patient = receivable[0].partner_id or self.partner_id
        insurer = self.insurance_company_id
        company = self.company_id
        currency = self.currency_id
        date = self.invoice_date or fields.Date.context_today(self)
        amount_company = currency._convert(amount, company.currency_id, company, date)
        label = f"Insurance Share - {self.name}"
        multi = currency != company.currency_id
        entry = self.env["account.move"].create(
            {
                "move_type": "entry",
                "journal_id": self._insurance_transfer_journal().id,
                "date": date,
                "invoice_date": date,
                "invoice_date_due": self.invoice_date_due,
                "company_id": company.id,
                "partner_id": insurer.id,
                "ref": label,
                "insurance_sale_order_id": self.insurance_sale_order_id.id,
                "insurance_invoice_role": "insurance",
                "insurance_patient_id": patient.id,
                "insurance_split_done": True,
                "insurance_sibling_invoice_id": self.id,
                "line_ids": [
                    (0, 0, {
                        "name": label, "account_id": account.id, "partner_id": insurer.id,
                        "debit": amount_company, "credit": 0.0,
                        **({"currency_id": currency.id, "amount_currency": amount} if multi else {}),
                    }),
                    (0, 0, {
                        "name": label, "account_id": account.id, "partner_id": patient.id,
                        "debit": 0.0, "credit": amount_company,
                        **({"currency_id": currency.id, "amount_currency": -amount} if multi else {}),
                    }),
                ],
            }
        )
        entry.action_post()
        patient_line = entry.line_ids.filtered(lambda l: l.partner_id == patient and l.credit)
        (receivable + patient_line).filtered(lambda l: not l.reconciled).reconcile()
        self.insurance_sibling_invoice_id = entry.id
        self.insurance_invoice_role = "patient"
        self.insurance_split_done = True
        return entry

    def _create_insurance_sibling_invoice(self):
        """Create (but don't yet post) the insurance company's own invoice
        for this draft patient invoice's covered lines, and shrink this
        invoice's own covered lines down to the customer's remaining share.

        The insurance invoice does NOT itemize per product - it gets one
        summarized line per distinct taxes combination found among the
        covered lines (in the common case, just one line total:
        "Insurance Share - <invoice name>"), posted to the default account of
        the insurance invoices journal - not to the income account of the
        patient's own lines. The insurance company is billed for a *share of
        the claim*, not the patient's product/service breakdown.

        Returns an empty recordset (nothing created) if no line on this
        invoice actually has any insurance coverage.
        """
        self.ensure_one()
        precision = self.currency_id.rounding
        company_partner = self.insurance_company_id
        patient_partner = self.partner_id
        ref_name = self.name or self.payment_reference or ""

        # The insurance invoice bills the insurer's *share of the claim*, not
        # another sale of the product - so it must NOT reuse the income
        # account of the patient's invoice lines (that one comes from the
        # product / category). It always posts to the default account of
        # the journal the insurance invoice is created in.
        journal = self.company_id.insurance_invoice_journal_id or self.journal_id
        income_account = journal.default_account_id

        # Group the covered amounts by taxes only (the account is the same
        # for all of them now); in the common case that is a single line.
        groups = {}  # tax_ids tuple -> {"amount": float, "tax_ids": recordset}
        any_covered = False
        for line in self.invoice_line_ids:
            # sudo(): whoever posts the invoice (billing/accounting) does not
            # necessarily have access to sales order lines.
            sale_line = line.sudo().sale_line_ids[:1]
            ratio_insurance = 0.0
            if sale_line and not float_is_zero(sale_line.price_subtotal, precision_rounding=precision):
                ratio_insurance = sale_line.insurance_amount / sale_line.price_subtotal
            ratio_insurance = max(0.0, min(1.0, ratio_insurance))
            if float_is_zero(ratio_insurance, precision_rounding=precision):
                continue  # nothing covered on this line - stays 100% customer

            any_covered = True
            insurance_amount = line.price_subtotal * ratio_insurance
            customer_price_unit = line.price_unit * (1 - ratio_insurance)

            key = tuple(sorted(line.tax_ids.ids))
            group = groups.setdefault(key, {"amount": 0.0, "tax_ids": line.tax_ids})
            group["amount"] += insurance_amount

            # Shrink the original (patient) line to just their own share.
            line.price_unit = customer_price_unit

        if not any_covered:
            return self.env["account.move"]

        if not income_account:
            raise UserError(
                f"Journal '{journal.display_name}' has no Default Account. It is used as the "
                "income account of the insurance company's invoice - set it in "
                "Accounting > Configuration > Journals (or pick another journal in "
                "Insurance > Configuration > Settings)."
            )

        sibling_line_vals = []
        for group in groups.values():
            label = f"Insurance Share - {ref_name}".strip(" -")
            if len(groups) > 1:
                tax_names = ", ".join(group["tax_ids"].mapped("name")) or "No tax"
                label = f"{label} ({tax_names})"
            sibling_line_vals.append(
                (
                    0,
                    0,
                    {
                        "name": label,
                        # IMPORTANT:
                        # This is a receivable/revenue document for the
                        # insurance share, NOT another product sale.
                        # Do not put product_id/product_uom_id here.
                        # Otherwise Sales/Invoicing Analysis counts the
                        # insurance invoice as an additional product sale,
                        # and product-related accounting can create an
                        # unwanted COGS impact.
                        "quantity": 1.0,
                        "price_unit": group["amount"],
                        "tax_ids": [(6, 0, group["tax_ids"].ids)],
                        "account_id": income_account.id,
                    },
                )
            )

        # NOTE: deliberately create() a brand-new invoice instead of
        # self.copy() - account.move._sanitize_vals() rejects CLEAR/SET
        # commands (needed to stop copy() from also duplicating this
        # invoice's own lines) on invoice_line_ids outright, even inside a
        # copy(). A plain create() only ever needs CREATE commands, so it
        # sidesteps that restriction entirely.
        sibling = self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": company_partner.id,
                "invoice_date": self.invoice_date,
                "invoice_date_due": self.invoice_date_due,
                "journal_id": journal.id,
                "currency_id": self.currency_id.id,
                "company_id": self.company_id.id,
                "invoice_line_ids": sibling_line_vals,
                "insurance_sale_order_id": self.insurance_sale_order_id.id,
                "insurance_invoice_role": "insurance",
                "insurance_patient_id": patient_partner.id,
                "insurance_company_id": False,
                "insurance_split_done": True,
                "insurance_sibling_invoice_id": self.id,
                "ref": f"Insurance Share - {self.name or self.payment_reference or ''}".strip(" -"),
            }
        )

        self.insurance_sibling_invoice_id = sibling.id
        self.insurance_invoice_role = "patient"
        self.insurance_split_done = True
        return sibling


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    sale_order_line_id = fields.Many2one(
        "sale.order.line",
        string="Originating Sale Order Line",
        copy=False,
        help="Informational link back to the sale order line this invoice "
        "line originated from.",
    )


class AccountPayment(models.Model):
    _inherit = "account.payment"

    insurance_claim_id = fields.Many2one(
        "insurance.claim",
        string="Insurance Claim",
        copy=False,
        # Only Insurance users may link a payment to a claim: the link makes
        # the payment count towards the claim's Total Paid.
        groups="insurance_management.group_insurance_user",
        help="Set when this payment was registered from an Insurance "
        "Claim's Register Payment wizard - a Claim can have several of "
        "these over time (partial payments).",
    )

    @api.constrains("insurance_claim_id", "partner_id", "payment_type")
    def _check_insurance_claim_link(self):
        """A payment may only count towards a claim if it is an incoming
        payment from that claim's insurance company - otherwise any unrelated
        payment could be tied to a claim to make it look paid."""
        for payment in self.filtered("insurance_claim_id"):
            claim = payment.insurance_claim_id.sudo()
            if payment.payment_type != "inbound" or payment.partner_id != claim.insurance_company_id.partner_id:
                raise ValidationError(
                    "A payment can only be linked to an insurance claim when it is an incoming "
                    "payment from that claim's insurance company."
                )


class AccountPaymentRegister(models.TransientModel):
    _inherit = "account.payment.register"

    def _reconcile_payments(self, to_process, *args, **kwargs):
        """On a single (split) insurance invoice a customer's payment must
        only settle the customer's receivable line, never the insurance
        company's share."""
        for vals in to_process:
            try:
                lines = vals.get("to_reconcile")
                payment = vals.get("payment")
            except AttributeError:
                continue
            if not lines or not payment or not lines.move_id.filtered("insurance_single_split"):
                continue
            partner = payment.partner_id.commercial_partner_id
            vals["to_reconcile"] = lines.filtered(
                lambda l: not l.move_id.insurance_single_split
                or l.account_id.account_type != "asset_receivable"
                or l.partner_id.commercial_partner_id == partner
            )
        return super()._reconcile_payments(to_process, *args, **kwargs)
