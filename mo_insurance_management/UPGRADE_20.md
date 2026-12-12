# Odoo 19 -> 20 port notes (mo_insurance_management 20.0.1.0.0)

Done by hand
- Manifest version 20.0.1.0.0; data list now loads security/ir.access.csv.
- ir.model.access.csv + ir.rule XML -> one ir.access.csv. The 7 multi-company
  rules are group-less rows with a domain (restrictions).
- pytz removed (report wizard uses self.env.tz).
- fa-* icons -> Material Symbols (view buttons, kanban, dashboard template/JS).
- t-esc -> t-out in the dashboard template.
- tests: _test_user_groups = None in InsuranceCommon.

NOT done / must be verified on a real Odoo 20
1. Dashboard Owl 3 port (done by hand, only partly tested): props = useProps(),
   useState -> proxy, useRef -> signal.ref(), resize listener via window,
   `this.` prefix + t-esc -> t-out in the template.
2. Icon ligature names must exist in Odoo's Material Symbols font subset.
3. company_ids inside ir.access domains: confirm it still evaluates.
4. res.groups.privilege (groups file) and product_uom_qty / product_uom_id
   field names on sale.order.line / account.move.line: confirm in 20.0.
5. Install on a clean 20 DB, run the tests, click through every role.
6. migrations/19.0.* folders are obsolete and can be deleted.
7. controllers/main.py: content_disposition now imported from odoo.http.stream (odoo.http is a package in 20).
8. sale_order_views.xml: order-line columns now added with position="inside" on the list (product_id/price_subtotal anchors failed on 20).
9. sale.order._create_invoices override now forwards *args/**kwargs (date arg removed in 20).
10. Patient: claim statement PDF + claim lines + Insurance Invoices list/search now show/group by patient.
11. NEW setting Single Invoice Mode (Insurance > Configuration > Settings): one full invoice + a journal entry that moves the insurance share to the insurer; claims/dashboard/aging/rejections work on that entry. UNTESTED - try on a test DB first.
12. Single Invoice Mode now splits the receivable INSIDE the invoice (two receivable lines: customer / insurer, Patient Share + Insurance Share header). Falls back to a transfer entry (chatter note) if Odoo refuses. Customer payments are limited to his line via account.payment.register._reconcile_payments. UNTESTED.
14. Single Invoice Mode: the split is now applied AFTER posting (Odoo regenerated the receivable lines during post). Both modes (setting) kept. UNTESTED.
15. Patient/Insurance share rows on the invoice: red while unpaid, green when paid.
16. Share rows carry their own title (PATIENT SHARE / INSURANCE SHARE) inside the text.
17. Insurance Transfer Journal setting removed (the first miscellaneous journal is used for fallback/rejection entries).
18. Insurance Settings: hide the false 'unsaved changes' indicator (CSS); the Save button in the form header does the save.
