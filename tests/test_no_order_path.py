"""NO ORDER PATH, ANYWHERE. This desk never sends an order: the trader
places every one by hand in TT, and IBKR is read for prices only.

The rule is held MECHANICALLY - by reading every module of the package
as code, not by trusting anyone to remember it - and it fails the build:

1. No module DEFINES, IMPORTS or CALLS an order path: IBKR's
   `placeOrder`, `cancelOrder`, `reqGlobalCancel` and their kin, the
   order classes, W3's `send_market_order` / `place_pending_limit` /
   `close_position_ticket`, or anything named `place_order`.
2. The IB library (`ib_async`, `ib_insync`, `ibapi`) is imported by ONE
   module only: `ibtrader/ib_feed.py`, the price module.

Every rule has a CONTROL: a planted module that breaks it must make the
check fail, or the check proves nothing.

This extends W3's `tests/test_algo.py` rule ("the Algo's code never
reaches an order") to the whole package.
"""

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

#: Names that ARE an order path. Defining one, importing one, calling
#: one or reading one as an attribute all count.
FORBIDDEN = {
    # IBKR's own (EClient, ib_async.IB)
    'placeOrder', 'cancelOrder', 'reqGlobalCancel', 'whatIfOrder',
    'bracketOrder', 'oneCancelsAll', 'exerciseOptions', 'reqAutoOpenOrders',
    'MarketOrder', 'LimitOrder', 'StopOrder', 'StopLimitOrder', 'Order',
    'Trade', 'reqOpenOrders', 'reqAllOpenOrders',
    # generic spellings
    'place_order', 'cancel_order_at_broker', 'submit_order', 'send_order',
    # W3's broker calls
    'send_market_order', 'place_pending_limit', 'close_position_ticket',
    'modify_pending', 'cancel_pending', 'place_limit', 'close_ticket',
}

#: The IB library, by every name it has had.
IB_LIBRARIES = ('ib_async', 'ib_insync', 'ibapi')

#: The ONE module allowed to import it.
PRICE_MODULE = 'ib_feed.py'


def _sources(root):
    for path in sorted((root / 'ibtrader').rglob('*.py')):
        yield path
    for name in ('start.py', 'run_coordinator.py'):
        if (root / name).exists():
            yield root / name
    # The scripts the trader runs against their own IB Gateway too.
    for path in sorted((root / 'tools').glob('*.py')):
        yield path


def order_paths(root=ROOT):
    """(file, line, what) for every forbidden name or IB import."""
    found = []
    for path in _sources(root):
        rel = path.relative_to(root).as_posix()
        tree = ast.parse(path.read_text(encoding='utf-8'), filename=rel)
        for node in ast.walk(tree):
            names = []
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                                 ast.ClassDef)):
                names.append(('defines', node.name))
            elif isinstance(node, ast.Attribute):
                names.append(('uses', node.attr))
            elif isinstance(node, ast.Name):
                names.append(('uses', node.id))
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                module = getattr(node, 'module', None) or ''
                for alias in node.names:
                    names.append(('imports', alias.name))
                    top = (module or alias.name).split('.')[0]
                    if top in IB_LIBRARIES and path.name != PRICE_MODULE:
                        found.append((rel, node.lineno,
                                      f'imports {top} outside '
                                      f'{PRICE_MODULE}'))
            elif isinstance(node, ast.Call) and (
                    getattr(node.func, 'id', None)
                    or getattr(node.func, 'attr', None)) in (
                        '__import__', 'import_module'):
                for arg in node.args:
                    if isinstance(arg, ast.Constant) and str(
                            arg.value).split('.')[0] in IB_LIBRARIES \
                            and path.name != PRICE_MODULE:
                        found.append((rel, node.lineno,
                                      f'imports {arg.value} dynamically'))
            elif isinstance(node, ast.Constant) and isinstance(
                    node.value, str) and node.value in FORBIDDEN:
                names.append(('names', node.value))
            for how, name in names:
                if name in FORBIDDEN:
                    found.append((rel, getattr(node, 'lineno', 0),
                                  f'{how} {name}'))
    return found


def test_no_module_defines_imports_or_calls_an_order_path():
    found = order_paths()
    assert found == [], (
        'an order path is in the package - this desk never sends an order:\n'
        + '\n'.join(f'  {f}:{line}  {what}' for f, line, what in found))


def test_the_price_module_is_the_one_place_the_ib_library_is_imported():
    """...and it IS imported there: a check that passes because the
    library is imported nowhere would pass on a desk with no prices."""
    source = (ROOT / 'ibtrader' / PRICE_MODULE).read_text(encoding='utf-8')
    tree = ast.parse(source)
    imported = {(getattr(n, 'module', None) or n.names[0].name).split('.')[0]
                for n in ast.walk(tree)
                if isinstance(n, (ast.Import, ast.ImportFrom))}
    assert 'ib_async' in imported


def _plant(tmp_path, name, source):
    package = tmp_path / 'ibtrader'
    package.mkdir(exist_ok=True)
    (package / '__init__.py').write_text('')
    (package / name).write_text(source)
    return tmp_path


@pytest.mark.parametrize('source', [
    'def place_order(x):\n    return x\n',
    'class Feed:\n    def go(self, ib):\n        ib.placeOrder(1, 2)\n',
    'def stop(ib):\n    ib.reqGlobalCancel()\n',
    'def stop(ib, o):\n    ib.cancelOrder(o)\n',
    'from ib_async import MarketOrder\n',
    'import ib_async\n',
    'from ib_insync import IB\n',
    'import ibapi.client\n',
    'getattr(object, "placeOrder")\n',
    'import importlib\nimportlib.import_module("ib_async")\n',
])
def test_CONTROL_a_planted_order_path_fails_the_check(tmp_path, source):
    """A module that defines, imports or calls an order path - or
    imports the IB library outside the price module - MUST be found."""
    root = _plant(tmp_path, 'planted.py', source)
    assert order_paths(root), f'not caught: {source!r}'


def test_CONTROL_the_price_module_may_import_ib_async_but_not_order(tmp_path):
    """ib_feed.py may import the library; it still may not touch an
    order path."""
    root = _plant(tmp_path, PRICE_MODULE, 'import ib_async\n')
    assert order_paths(root) == []
    root = _plant(tmp_path, PRICE_MODULE,
                  'import ib_async\n\ndef f(ib):\n    ib.placeOrder(1, 2)\n')
    assert order_paths(root)


def test_CONTROL_an_innocent_module_passes(tmp_path):
    root = _plant(tmp_path, 'innocent.py',
                  'def record(x):\n    return {"ok": True, "x": x}\n')
    assert order_paths(root) == []


# -- The TT bridge (C#, ttbridge/) ----------------------------------------
#
# The TT .NET SDK CAN place orders. The bridge must use its PRICE side
# only, so any order, trade or fill class of the SDK - or a call that
# sends one - fails the build, read off the source with comments and
# strings removed (a comment SAYING "no OrderProfile" is fine).

import re

TT_FORBIDDEN = re.compile(
    r'\b(Order\w*|\w*Order|TradeSubscription|InstrumentTradeSubscription'
    r'|AlgoTradeSubscription|\w*TradeSubscription\w*|SendOrder|BuySell'
    r'|OrderProfile|OrderAdded|OrderFilled|Fill\w*Event\w*|Fill)\b')


def _strip_csharp(source):
    """The C# with // and /* */ comments and string literals blanked."""
    source = re.sub(r'/\*.*?\*/', ' ', source, flags=re.S)
    source = re.sub(r'@?\$?"(?:\\.|[^"\\])*"', '""', source)
    source = re.sub(r"'(?:\\.|[^'\\])'", "''", source)
    return re.sub(r'//[^\n]*', '', source)


def tt_order_paths(root=ROOT):
    found = []
    for path in sorted((root / 'ttbridge').rglob('*.cs')):
        rel = path.relative_to(root).as_posix()
        code = _strip_csharp(path.read_text(encoding='utf-8'))
        for number, line in enumerate(code.splitlines(), 1):
            for match in TT_FORBIDDEN.finditer(line):
                found.append((rel, number, match.group(0)))
    return found


def test_the_tt_bridge_has_no_order_path():
    assert (ROOT / 'ttbridge' / 'Program.cs').exists()
    found = tt_order_paths()
    assert found == [], (
        'the TT bridge touches an order class - it reads prices only:\n'
        + '\n'.join(f'  {f}:{line}  {what}' for f, line, what in found))


@pytest.mark.parametrize('source', [
    'var profile = new OrderProfile(account, instrument);\n',
    'var ts = new InstrumentTradeSubscription(d, instrument);\n',
    'ts.SendOrder(profile);\n',
    'profile.BuySell = BuySell.Buy;\n',
    'var t = new TradeSubscription(d);\n',
    'ts.OrderFilled += OnFill;\n',
])
def test_CONTROL_a_planted_tt_order_call_fails_the_check(tmp_path, source):
    (tmp_path / 'ttbridge').mkdir()
    (tmp_path / 'ttbridge' / 'Planted.cs').write_text(source)
    assert tt_order_paths(tmp_path), f'not caught: {source!r}'


def test_CONTROL_comments_and_strings_naming_orders_pass(tmp_path):
    (tmp_path / 'ttbridge').mkdir()
    (tmp_path / 'ttbridge' / 'Ok.cs').write_text(
        '// no OrderProfile, no SendOrder here\n'
        '/* TradeSubscription is never used */\n'
        'Console.WriteLine("no OrderProfile");\n'
        'var p = new PriceSubscription(i, d);\n')
    assert tt_order_paths(tmp_path) == []
