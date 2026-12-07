"""Regression boundaries found in the real CSMAR export and original PDFs."""
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import verify_original_earnings as original
from prepare_samples_v2 import strict_a_privacy

class Doc(list):
    def __enter__(self):return self
    def __exit__(self,*args):pass
class Page:
    def __init__(self,text):self.text=text
    def get_text(self,*args):return self.text
    def find_tables(self):return SimpleNamespace(tables=[])

class NativeEarningsTests(unittest.TestCase):
    def test_adjacent_table_cells_do_not_extend_decimal_digits(self):
        text='2023年主要会计数据\n单位：元 币种：人民币\n归属于上市公司股东的净利润（元）\n12,345,678.90\n98,765,432.10\n'
        with patch.object(original.pymupdf,'open',return_value=Doc([Page(text)])):
            r=original.parse_actual('unused',2023)
        self.assertEqual(r['value'],12345678.90)

    def test_thousand_yuan_integer_and_adjusted_alternative(self):
        text='2023年主要会计数据\n单位：千元 币种：人民币\n归属于上市公司股东的净利润\n4,822,814\n12,133,000\n剔除股份支付影响的归属于上市公司股东的净利润\n6,000,000\n'
        with patch.object(original.pymupdf,'open',return_value=Doc([Page(text)])):
            r=original.parse_actual('unused',2023)
        self.assertEqual(r['value'],4822814000)

    def test_rounded_narrative_cannot_override_exact_annual_row(self):
        text='2023年主要会计数据\n单位：元\n归属于上市公司股东的净利润\n-527,813,327.29\n本年实现归属于母公司所有者的净利润-5.28亿元。'
        with patch.object(original.pymupdf,'open',return_value=Doc([Page(text)])):
            r=original.parse_actual('unused',2023)
        self.assertEqual(r['value'],-527813327.29)

    def test_a_masks_calendar_and_formal_ratings_preserves_operating_context(self):
        p=[dict(paragraph_id='P0001',text='2023年1月5日维持买入评级，股东拟增持。中性情景下2024E订单承压。')]
        with patch('prepare_samples_v2.V2',Path('/not_a_real_directory')):
            p,_=strict_a_privacy(p,[],dict(stock_code='000001',stock_name='测试公司',available_date='2023-01-05'))
        self.assertNotIn('2023',p[0]['text']);self.assertNotIn('2024',p[0]['text']);self.assertNotIn('买入',p[0]['text'])
        self.assertIn('股东拟增持',p[0]['text']);self.assertIn('中性情景',p[0]['text'])

if __name__=='__main__':unittest.main()
