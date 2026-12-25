import sys
from datetime import date
import pytest, sqlite3, subprocess, concurrent.futures, json, shutil
import insights as m

T = "2026-12-25"
n = "灯"
s = "2026-12-01"


def row(k, **kw):
    return dict(dict(type=k, name=n, day=T, evidence="样例一"), **kw)


asset = row("物品", model="一", state="持有", bought=s, mail=1)
quote = row(
    "报价",
    model="一",
    spec="标配",
    currency="CNY",
    compatible="是",
    price="0.10",
    extra="0.20",
)
charge = row("消费", currency="CNY", kind="付款", amount="12.01", mail=1)
work = row(
    "经验",
    symptom="导出失败",
    action="更换输出格式",
    test="三次导出成功",
    scope="简体文档",
)
act = row("活动", status="完成", actual=10, planned=15, energy=3)


@pytest.fixture
def f():
    db = sqlite3.connect(":memory:")
    v = 0

    def send(op="新增", data=None, **kw):
        nonlocal v
        q = dict(op=op, source="webchat")
        if op in ["新增", "更正", "撤销"]:
            q.update(explicit=True, rev=v)
        elif op not in ("列表", "详情"):
            q.update(name=n)
        if data:
            q["data"] = data
        q.update(kw)
        with db:
            r = m.run(db, q, T)
        v = r["rev"]
        return r

    yield send
    db.close()


@pytest.mark.parametrize("src", ["group", "timer", "mail", "agent", None])
def test_channel(f, src):
    with pytest.raises(ValueError):
        f("列表", source=src)


@pytest.mark.parametrize(
    "data",
    [
        dict(asset, day="2026-02-29"),
        dict(asset, day="2027-01-01"),
        dict(asset, state="候选"),
        dict(asset, end=T),
        dict(asset, mail=True),
        dict(quote, price="-1"),
        dict(quote, price="1e2"),
        dict(quote, extra="0.001"),
        dict(quote, currency="JPY"),
        dict(quote, price=1.2),
        dict(charge, kind="已扣？"),
        dict(work, test=""),
        dict(work, scope="192.168.0.1"),
        dict(work, action="/home/test"),
        dict(work, action="api_key abc"),
        dict(work, action="user@test"),
        dict(work, action="https://site"),
        dict(work, extra="x"),
        dict(act, status="计划"),
        dict(act, hit=1),
        dict(act, energy=6),
        dict(act, metric="速度", hit=2, total=1),
    ],
)
def test_bad(f, data):
    with pytest.raises(ValueError):
        f(data=data)
    assert f("列表")["rev"] == 0


def test_state(f):
    with pytest.raises(ValueError):
        f(data=asset, explicit=False)
    f(data=asset)
    assert f(data=asset, source="weixin")["重复未写"] == 1
    with pytest.raises(ValueError):
        f(data=act, rev=0)
    with pytest.raises(ValueError):
        f(data=dict(asset, model="二"))
    f("更正", dict(asset, start=s, end=T, basis="厂家条款"), id=1)
    assert "范围" in f("保修")["结果"][2]
    f(data=row("物品", state="候选", model="二"))
    assert len(f("保修")["结果"]) == 2
    f("撤销", id=2)
    assert f("保修")["结果"] == {3: "非确认持有"}


def test_asset(f):
    f(data=asset)
    assert "不全" in f("保修")["结果"][1]
    f("更正", dict(asset, start=s, end=s, basis="凭证"), id=1)
    assert "已过" in f("保修")["结果"][2]


def test_shop(f):
    for i, x in enumerate(
        [
            {},
            dict(currency="USD"),
            dict(compatible="未知"),
            dict(day=s),
            dict(spec="套机", price="3"),
        ]
    ):
        f(data=dict(quote, evidence=str(i), **x))
    a = dict(quote, evidence="缺")
    del a["extra"]
    f(data=a)
    q = dict(
        budget=".30".replace(".", "0."),
        currency="CNY",
        purpose="补光",
        constraint="卡口",
    )
    z = f("比价", **q)["结果"]
    assert (
        len(z["未比较"]) == 4
        and z["按规格"]["标配"][0]["总价"] == "0.30"
        and not z["按规格"]["套机"][0]["预算内"]
    )
    f(data=dict(quote, evidence="0", price="5"))
    assert "标配" not in f("比价", **q)["结果"]["按规格"]


def test_money(f):
    def z():
        return f("价值", start=s, end=T)["结果"]["分币种"]

    f(data=charge)
    f(data=asset)
    f(data=row("使用", start=s, uses=2))
    assert z()["CNY"]["期内付款每次使用"] == "6.01"
    with pytest.raises(ValueError):
        f(data=row("使用", start=T, uses=1))
    with pytest.raises(ValueError):
        f(data=dict(charge, mail=2, amount="13"))
    f(data=row("消费", kind="续费预告", currency="CNY", amount="24"))
    f(data=row("消费", kind="退款", currency="CNY", amount="1"))
    f(data=row("消费", kind="付款", currency="USD", evidence="二"))
    r = z()
    assert (
        r["CNY"]["付款"]["已知小计"] == "12.01"
        and r["USD"]["付款"]["已知小计"] is None
        and "期内付款每次使用" not in r["CNY"]
    )


def test_decision(f):
    f(
        data=row(
            "决策",
            need="节约",
            options="买或借",
            choice="借",
            why="临时",
            review="每周用",
        )
    )
    assert f("回看")["结果"][0][-1] == "结果待核"


def test_article(f):
    f(data=work)
    assert f("复用")["结果"][1]["缺口"]
    a = f("草稿", id=1)["结果"][1]["内部初稿"]
    assert "无法确定" in a and "三次导出成功" in a and "经验 1" in a
    f("撤销", id=1)
    assert not f("复用")["依据"]
    with pytest.raises(ValueError):
        f("草稿", id=1)


def test_analysis(f):
    f(data=row("活动", status="计划", planned=100))
    assert f("分析")["结果"]["实报分钟"] is None
    f(data=row("活动", status="延期", day=s, reason="天气"))
    f(data=act | {"evidence": "二"})
    z = f("分析")["结果"]
    assert (
        z["实报分钟"] == 10
        and z["配对实际减计划分钟"] == -5
        and z["延期原因"]["天气"] == 1
        and "不足" in z["下一步"]
    )


def test_trend(f):
    for i in range(6):
        f(
            data=dict(
                act,
                day=f"2026-{10 + i // 2}-{1 + i % 2:02d}",
                metric="合格率",
                hit=i // 2 + 1,
                total=4,
            )
        )
        v = f("分析")["结果"]["指标"]["合格率"]["末期减首期百分点"]
        assert v == (None if i < 5 else 50)


def test_multi(tmp_path):
    path = shutil.copy(m.__file__, tmp_path)

    def send(q):
        return subprocess.run(
            [sys.executable, "-B", path],
            input=json.dumps(q),
            text=True,
            capture_output=True,
        )

    q = dict(
        op="新增",
        source="webchat",
        explicit=True,
        rev=0,
        data=dict(asset, day=str(date.today()), bought=str(date.today())),
    )
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        assert sorted(x.returncode for x in pool.map(send, [q] * 6)) == [
            0,
            2,
            2,
            2,
            2,
            2,
        ]
    assert (
        json.loads(send(dict(op="列表", source="weixin")).stdout)["rev"] == 1
        and (tmp_path / "insights.sqlite").stat().st_mode & 0o777 == 0o600
    )


@pytest.mark.parametrize("bad", ["未验证", "待核实", "未知", "未测试"])
def test_gap(f, bad):
    with pytest.raises(ValueError):
        f(data=dict(work, test=bad))
    assert not f("复用")["依据"]


def test_suspect(f):
    f(data=charge)
    f(data=dict(charge, mail=2, evidence="另一个渠道"))
    f(data=row("使用", start=s, uses=4))
    a = f("价值", start=s, end=T)["结果"]["分币种"]["CNY"]
    assert (
        a["付款"]["疑似重复未计"] == [1, 2]
        and a["付款"]["已知小计"] is None
        and not a["付款"]["未知"]
        and "期内付款每次使用" not in a
    )


def test_preview(f):
    f(data=work)
    a = f("草稿", id=1, preview=[dict(work, test="单次试验通过")])
    assert a["仅临时数据"] and "单次试验通过" in str(a) and "三次导出成功" not in str(a)
    assert f("列表")["rev"] == 1 and "三次导出成功" in str(f("复用"))
    with pytest.raises(ValueError):
        f("分析", preview=[act, act])
    with pytest.raises(ValueError):
        f("新增", data=work, preview=[act])
    assert f("列表")["rev"] == 1
