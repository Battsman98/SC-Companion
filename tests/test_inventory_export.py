import asyncio
from io import BytesIO
from types import SimpleNamespace

from openpyxl import load_workbook
import pytest

import src.web as web
from src.cache import SQLiteCache
from src.trade_stores import parse_store_inventory_xlsx


@pytest.mark.parametrize(("discount", "price"), [(None, 500), (50, 250), (100, 0)])
def test_inventory_export_filters_categories_blanks_notes_and_adds_sell_prices(monkeypatch, discount, price) -> None:
    items = [
        {
            "name": "FS-9 LMG",
            "category": "Weapons",
            "item_type": "Primary",
            "item_size": "",
            "location": "Everus Harbor",
            "quantity": 2,
            "quality": None,
            "volume_scu": None,
            "notes": "Do not export this note",
            "updated_at": "2026-08-02T12:00:00Z",
        },
        {
            "name": "Gold",
            "category": "Commodities",
            "item_type": "Ore",
            "item_size": "",
            "location": "Everus Harbor",
            "quantity": 4,
            "quality": None,
            "volume_scu": 1,
            "notes": "Hidden",
            "updated_at": "2026-08-02T12:00:00Z",
        },
    ]

    class Cache:
        async def backfill_user_inventory_item_types(self, *_args):
            pass

        async def user_inventory_items(self, *_args, item_type=None):
            assert item_type == "Primary"
            return [item for item in items if item["item_type"] == item_type]

    class Sources:
        async def inventory_sell_price_comparison(self, names):
            assert names == ["FS-9 LMG"]
            return {"fs 9 lmg": {"terminal_average": 125.5, "player_average": 500}}

    monkeypatch.setattr(web, "state", lambda: SimpleNamespace(cache=Cache(), sources=Sources()))
    response = asyncio.run(
        web.export_my_inventory(
            location=None,
            category=["Weapons"],
            query=None,
            sort_by="location",
            selling=True,
            filename="My Everus / Weapons.xlsx",
            item_type=" Primary ",
            seller_discount=discount,
            user=SimpleNamespace(id=7),
        )
    )

    workbook = load_workbook(BytesIO(response.body))
    sheet = workbook.active
    assert sheet["A1"].value == "My Everus - Weapons"
    assert sheet["A1"].font.bold and sheet["A1"].font.sz == 24
    assert sheet["B2"].value == (None if discount is None else discount / 100)
    headers = [cell.value for cell in sheet[3]]
    assert "Updated At" not in headers
    assert headers[:6] == ["Location", "Category", "Item Type", "Quantity", "Name", "Size"]
    assert "Selected Sell Price (aUEC)" not in headers
    assert headers[8:] == ["Average UEX Player Seller Price (aUEC)", "My price", "Notes"]
    assert sheet.max_row == 4
    assert sheet["D4"].value == 2
    assert sheet["E4"].value == "FS-9 LMG"
    assert sheet["F4"].value is None
    assert sheet["I4"].value == 500
    assert sheet["J4"].value == price
    assert sheet["K4"].value is None
    assert sheet["K4"].border.left.style == "thin"
    assert sheet["K2"].value == "Make a Cart"
    assert sheet["K2"].hyperlink.location == "'Cart'!A1"
    assert sheet.freeze_panes == "A4"
    assert sheet.auto_filter.ref == "A3:K4"
    assert response.headers["content-disposition"] == 'attachment; filename="My Everus - Weapons.xlsx"'
    assert parse_store_inventory_xlsx(response.body).items[0].price == str(price)

    cart = workbook["Cart"]
    assert cart["A2"].value == "Buyer name" and cart["B2"].value is None
    assert "TRIM(B2)" in cart["A1"].value and '"Buyer Cart"' in cart["A1"].value
    assert cart["F2"].hyperlink.location == "'Station Inventory'!A1"
    assert [cell.value for cell in cart[5][:6]] == [
        "Item", "Category", "Item Type", "Quantity", "My price", "Subtotal (aUEC)",
    ]
    assert cart.auto_filter.ref == "A5:F35"
    assert cart["H2"].value == "FS-9 LMG"
    assert "'Station Inventory'!$B$4:$B$4" in cart["B6"].value
    assert "'Station Inventory'!$C$4:$C$4" in cart["C6"].value
    assert "'Station Inventory'!$J$4:$J$4" in cart["E6"].value
    picker, quantity = cart.data_validations.dataValidation
    assert picker.type == "list" and str(picker.sqref) == "A6:A35" and picker.formula1 == "$H$2:$H$2"
    assert quantity.operator == "greaterThan" and str(quantity.sqref) == "D6:D35"
    assert "ROW()" in cart["F6"].value
    assert "SUM(F6:F35)" in cart["F4"].value


def test_inventory_export_backfills_blank_types_before_filtering(tmp_path, monkeypatch) -> None:
    async def check_export():
        cache = await SQLiteCache.create(str(tmp_path / "inventory.sqlite3"))
        monkeypatch.setattr(web, "state", lambda: SimpleNamespace(cache=cache))
        await cache.save_user_inventory_item(7, "Novian Crossbow", "Weapons", "Orison", 1)
        await cache.save_user_inventory_item(7, "Palatino Core Stronghold", "Armor", "Orison", 1)
        await cache.save_user_inventory_item(7, "Arclight Pistol", "Weapons", "Orison", 1, item_type="Special")
        await cache.save_user_inventory_item(7, "Unrecognized Item", "Weapons", "Orison", 1)
        await cache.save_user_inventory_item(8, "HMG Vendetta", "Weapons", "Orison", 1)

        response = await web.export_my_inventory(
            location=None, category=["Weapons"], query=None, sort_by="name",
            filename="inventory.xlsx", item_type="Primary", user=SimpleNamespace(id=7),
        )
        workbook = load_workbook(BytesIO(response.body), read_only=True)
        assert workbook.sheetnames == ["Station Inventory"]
        sheet = workbook.active
        title, headers, *rows = sheet.values
        assert title[0] == "inventory"
        assert headers == ("Location", "Category", "Item Type", "Quantity", "Name", "Size", "Quality", "Volume SCU", "Notes")
        assert [(row[2], row[4]) for row in rows] == [("Primary", "Novian Crossbow")]

        saved = {item["name"]: item["item_type"] for item in await cache.user_inventory_items(7)}
        assert saved == {
            "Arclight Pistol": "Special",
            "Novian Crossbow": "Primary",
            "Palatino Core Stronghold": "Core",
            "Unrecognized Item": None,
        }
        assert (await cache.user_inventory_items(8))[0]["item_type"] is None
        await cache.close()

    asyncio.run(check_export())
