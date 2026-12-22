"""Offline Python example using the original secretary's standalone helpers."""
import json
import sys

from calculator import calculate, quick_compare
from spoken_text import brief


def verify_budget(receipt):
    """Check the JS price list independently, using decimal arithmetic."""
    items = receipt.get("items")
    if (receipt.get("status") != "verified" or not isinstance(items, list)
            or len(items) != 10 or not all(isinstance(item, dict)
                and type(item.get("fen")) is int and 0 < item["fen"] <= 1000000
                for item in items)):
        raise ValueError("请输入演练程序生成的十项清单")
    expression = "(" + "+".join(str(item["fen"]) for item in items) + ")/100"
    total = calculate(expression)["value"]
    delta = calculate(total + "-100")["value"]
    verdict = "未超预算" if delta.startswith("-") or delta == "0" else "超出预算" + delta + "元"
    return brief(f"十项清单合计{total}元。{verdict}。")


def compare_demo():
    # Synthetic package sizes. Unit price alone can be misleading.
    result = quick_compare("6元10个，5元7个，至少买14个，整包哪个划算")
    return brief(f"单价最低的是{result['best_unit_price']}。"
                 f"买够14个，总价最低的是{result['lowest_total_price']}。")


if __name__ == "__main__":
    if sys.argv[1:] == ["--compare"]:
        print(compare_demo())
    else:
        try:
            data = json.load(sys.stdin)
            if not isinstance(data, dict):
                raise ValueError
            print(verify_budget(data))
        except (ValueError, TypeError):
            sys.exit("需要完整的清单 JSON，请运行 README 中的演示命令。")
