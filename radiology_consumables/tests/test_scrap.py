from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import RcCommon


@tagged('post_install', '-at_install')
class TestScrapAllocation(RcCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Wizard = cls.env['rc.exam.scrap.wizard']
        cls.no_lot = cls.env['stock.lot']
        cls.exam = cls.Exam.create({'room_id': cls.room.id})
        cls.line_a = cls._add(cls, cls.syringe, 3)
        cls.line_b = cls._add(cls, cls.syringe, 2)

    def _add(self, product, qty, lot=None, phase='prep'):
        return self.Line.create({
            'consumption_id': self.exam.id, 'product_id': product.id, 'phase': phase,
            'qty_planned': qty, 'qty_done': qty, 'lot_id': lot.id if lot else False})

    def _candidates(self, product):
        return self.exam.line_ids.filtered(lambda l: l.product_id == product)

    def test_split_over_lines(self):
        capacity = {}
        result = self.Wizard._rc_allocate(
            self._candidates(self.syringe), 4, self.no_lot, capacity, True)
        self.assertEqual([(l, q) for l, q in result], [(self.line_a, 3), (self.line_b, 1)])

    def test_capacity_is_shared_between_wizard_rows(self):
        capacity = {}
        cands = self._candidates(self.syringe)
        self.Wizard._rc_allocate(cands, 4, self.no_lot, capacity, True)
        result = self.Wizard._rc_allocate(cands, 1, self.no_lot, capacity, True)
        self.assertEqual(result, [(self.line_b, 1)])
        with self.assertRaises(UserError):
            self.Wizard._rc_allocate(cands, 1, self.no_lot, capacity, True)

    def test_more_than_the_exam_holds_is_refused(self):
        with self.assertRaises(UserError):
            self.Wizard._rc_allocate(
                self._candidates(self.syringe), 6, self.no_lot, {}, True)

    def test_replace_mode_keeps_exam_quantity_and_has_no_cap(self):
        result = self.Wizard._rc_allocate(
            self._candidates(self.syringe), 10, self.no_lot, {}, False)
        self.assertEqual(result, [(self.line_a, 10)])

    def test_same_lot_is_used_first(self):
        vals = {'name': 'RC Lot Product', 'type': 'consu'}
        if 'is_storable' in self.env['product.product']._fields:
            vals['is_storable'] = True
        vals['tracking'] = 'lot'
        product = self.env['product.product'].create(vals)
        lot_1 = self.env['stock.lot'].create({
            'name': 'RC-L1', 'product_id': product.id, 'company_id': self.env.company.id})
        lot_2 = self.env['stock.lot'].create({
            'name': 'RC-L2', 'product_id': product.id, 'company_id': self.env.company.id})
        first = self._add(product, 2, lot_1)
        second = self._add(product, 2, lot_2)
        result = self.Wizard._rc_allocate(self._candidates(product), 1, lot_2, {}, True)
        self.assertEqual(result, [(second, 1)])
        result = self.Wizard._rc_allocate(self._candidates(product), 1, lot_1, {}, True)
        self.assertEqual(result, [(first, 1)])

    def test_wizard_quantity_in_exam_and_open_products(self):
        wizard = self.Wizard.create({'exam_id': self.exam.id})
        self.assertEqual(wizard.available_product_ids, self.syringe)
        wizard.write({'line_ids': [Command.create({'product_id': self.syringe.id, 'qty': 1})]})
        self.assertEqual(wizard.line_ids.qty_exam, 5)

    def test_locked_stage_products_are_not_offered(self):
        self._add(self.cannula, 1, phase='post')
        self.exam.sudo().write({'state': 'prep'})
        wizard = self.Wizard.create({'exam_id': self.exam.id})
        self.assertEqual(wizard.available_product_ids, self.cannula)
