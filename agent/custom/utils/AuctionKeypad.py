"""一槌定暴富竞价键盘。只识别屏幕及规划数字键，不清空或提交出价。"""
import re
from decimal import Decimal


LIMIT = 120_000
# 1280×720，右侧的退格、倍率、上次出价和清空不属于数字区。
_KEYS = {
    label: (x, y)
    for y, row in zip((303, 385, 467, 549), (("1", "2", "3"), ("4", "5", "6"),
                                             ("7", "8", "9"), ("0", "00", "0000")))
    for x, label in zip((436, 572, 708), row)
}
_INTEGER = r"(?:0|[1-9][0-9]{0,9}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,3})"
_RANGE = re.compile(rf"可[输輸]入[范範][围圍]:?({_INTEGER})[~～〜\-至]({_INTEGER})")
_UNKNOWN = (-1, None, None)


def keypad(s):
    """识别同一帧出价栏。非键盘返回 None，无法交叉核实的金额为 -1。"""
    # 背景右下也有“出价”，左边的玩家历史记录也可能含“万”。
    title = s.hit("^出[价價]$", 576, 85, 704, 130)
    clear = s.hit("^清空$", 799, 522, 887, 578)
    previous = s.hit("^上次出[价價]$", 790, 440, 900, 493)
    if not (title or clear or previous):
        return None
    if not (title and clear and s.hit("^出[价價]$", 570, 615, 710, 673)):
        return _UNKNOWN

    # 不拼接漏识或重叠的数字框，也不单凭缩写推断完整金额。
    main = s.region(375, 149, 905, 201)
    sub = s.region(375, 202, 905, 247)
    if len(main) != 1 or len(sub) != 1:
        return _UNKNOWN
    full, caption = main[0][0], sub[0][0]
    if not re.fullmatch(_INTEGER, full):
        return _UNKNOWN
    amount = int(full.replace(",", ""))
    if amount == 0:
        span = _RANGE.fullmatch(caption)
        if not span:
            return _UNKNOWN
        low, high = (int(n.replace(",", "")) for n in span.groups())
        return (0, low, high) if low <= high else _UNKNOWN

    # 漏掉末键「0000」时，120,000 会变成两行「12」。这类小额只能用于纠错。
    if amount < 10000 and re.fullmatch(_INTEGER, caption) and int(caption.replace(",", "")) == amount:
        return amount, None, None

    # 40,000 显示 4.00万，120,000 显示 12.0万。保留小数精度，拒绝不一致的读数。
    short = re.fullmatch(r"([0-9]{1,6}(?:\.[0-9]{1,4})?)[万萬]", caption)
    if not short or Decimal(short[1]) * 10000 != amount:
        return _UNKNOWN
    return amount, None, None


def keys(amount: int) -> list[tuple[int, int]]:
    """从空出价栏开始，按从高位到低位的顺序规划最少数字键。"""
    if type(amount) is not int or not 0 < amount <= LIMIT:
        raise ValueError(f"竞价必须是 1 到 {LIMIT} 之间的整数")
    return [_KEYS[part] for part in re.findall(r"0000|00|[0-9]", str(amount))]
