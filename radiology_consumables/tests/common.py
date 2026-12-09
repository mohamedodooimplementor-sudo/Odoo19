from odoo import Command
from odoo.tests.common import TransactionCase, new_test_user


class RcCommon(TransactionCase):
    """Shared data: products, a room with one nurse and a template with conditions."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Exam = cls.env['rc.exam.consumption']
        cls.Line = cls.env['rc.exam.consumption.line']
        Product = cls.env['product.product']
        cls.syringe = Product.create({'name': 'RC Syringe', 'type': 'consu'})
        cls.cannula = Product.create({'name': 'RC Cannula', 'type': 'consu'})
        cls.gown = Product.create({'name': 'RC Gown', 'type': 'consu'})
        cls.antihistamine = Product.create({'name': 'RC Antihistamine', 'type': 'consu'})
        cls.shared_item = Product.create({'name': 'RC Contrast or Allergy Kit', 'type': 'consu'})
        cls.manual_item = Product.create({'name': 'RC Manual Item', 'type': 'consu'})

        cls.nurse = new_test_user(
            cls.env, login='rc_test_nurse', groups='radiology_consumables.group_rc_nurse')
        cls.other_nurse = new_test_user(
            cls.env, login='rc_test_other_nurse', groups='radiology_consumables.group_rc_nurse')
        cls.room = cls.env['stock.location'].create({
            'name': 'RC Test Room', 'usage': 'internal', 'is_room': True,
            'rc_responsible_ids': [Command.link(cls.nurse.id)],
        })

        def tline(product, phase='prep', **flags):
            return Command.create(dict(product_id=product.id, phase=phase, qty=1.0, **flags))

        cls.template = cls.env['rc.consumption.template'].create({
            'name': 'RC Test Template',
            'line_ids': [
                tline(cls.syringe),                                        # always
                tline(cls.cannula, on_contrast=True),
                tline(cls.gown, on_gown=True),
                tline(cls.antihistamine, 'post', on_allergy=True),
                tline(cls.shared_item, 'post', on_contrast=True, on_allergy=True),
            ],
        })

    def _exam(self, **vals):
        vals.setdefault('room_id', self.room.id)
        vals.setdefault('template_id', self.template.id)
        exam = self.Exam.create(vals)
        exam._rc_fill_lines()
        return exam

    def _products(self, exam):
        return exam.line_ids.product_id
