from unittest import TestCase
import httpx

from relaydesk.apple_store import Shelf, lookup, route
from relaydesk.feishu_bridge import render


class StoreSearchTests(TestCase):
    def test_route_and_followup(self):
        self.assertEqual(route("Mac系列最新的产品是什么？价格是多少？", ""), ("mac","mac"))
        self.assertEqual(route("那价格呢？", "介绍 iPad Air"), ("ipad","ipadair"))
        self.assertEqual(route("那 iPhone 呢？", "Mac 多少钱"), ("iphone","iphone"))
        self.assertIsNone(route("我的 iPhone 无法充电", ""))
        self.assertIsNone(route("快递什么时候到", "Mac 最新产品"))
        self.assertIsNone(route("多少钱", ""))

    def test_latest_and_failure(self):
        def fixture(family):
            return [("Mac 示例款","1234"),("新款 Mac 测试版","12,345")]
        text = render(lookup("Mac 最新产品多少钱",search=fixture))
        self.assertIn("12,345", text)
        self.assertNotIn("示例款", text)
        self.assertIn("https://www.apple.com.cn/shop/buy-mac", text)
        def unavailable(family):
            raise httpx.ReadTimeout("timeout")
        self.assertIn("无法核实",render(lookup("Mac 售价",search=unavailable)))
        self.assertIn("未找到",render(lookup("iPhone 15 价格",search=lambda _: [("iPhone 15 Pro","1234")])))

    def test_extract_only_priced_catalog_cards(self):
        shelf = Shelf()
        shelf.feed('<a data-slot-name="shelf-1"><div>新款 测试商品</div>深入探索 <span>RMB 1,234</span> 起 购买</a>'
                   '<a data-slot-name="shelf-2">测试配件 深入探索 RMB 100 起 购买</a>')
        self.assertEqual(shelf.products,[("新款 测试商品","1,234")])
