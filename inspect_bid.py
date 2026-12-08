"""공고 점검: 공고번호를 주면 API 원본(공고·참가지역·면허제한)과 우리 시스템의 참가 가능 판단을 출력.

공개 정보(공고 내용)만 출력하고 회사 투찰 정보는 출력하지 않음.
사용: python inspect_bid.py R26BK01816770 R26BK01818339
"""
import json
import sys

import numpy as np
import pandas as pd

import api_client
import db
from config import load_settings

KEYS_HINT = ("rgn", "Rgn", "lmt", "Lmt", "lcns", "Lcns", "prtcpt", "Prtcpt", "indstryty", "Indstryty",
             "cnstty", "Cnstty", "Yn", "cmpt", "Cmpt", "arslt", "pq", "dsgnt", "jntcontrct", "mainCnsttyNm", "bidNtceNm",
             "cntrctCnclsMthdNm", "presmptPrce", "sucsfbidLwltRate", "ntceKindNm")


def show(label, items, full=False):
    print(f"  {label}: {len(items)}건")
    for it in items[:5]:
        sub = it if full else {k: v for k, v in it.items() if any(h in k for h in KEYS_HINT) and v not in ("", None)}
        print("    ", json.dumps(sub, ensure_ascii=False)[:1500])


def inspect(no: str, ord_: str = "000") -> None:
    print(f"\n===== {no}-{ord_} =====")
    for op, divs in (("bid_list", ["2", "3", "1"]), ("regions", ["2", "1"]), ("licenses", ["2", "1"])):
        for div in divs:
            for o in dict.fromkeys([ord_, "000", "001"]):
                p = {"inqryDiv": div, "bidNtceNo": no, "bidNtceOrd": o}
                try:
                    items, total = api_client.call(op, p, rows=100)
                except Exception as e:  # noqa: BLE001
                    print(f"  {op} inqryDiv={div} ord={o}: 오류 {str(e)[:150]}")
                    continue
                mine = [x for x in items if str(x.get("bidNtceNo")) == no]
                print(f"  {op} inqryDiv={div} ord={o}: 응답 {len(items)}건(전체 {total}) · 이 공고 {len(mine)}건")
                if mine:
                    show(op, mine, full=(op != "bid_list"))
                    break
            else:
                continue
            break
    # 우리 시스템 판단
    try:
        import analysis
        df = analysis.load_dataset()
        r = df[df["bid_no"] == no]
        if r.empty:
            print("  [시스템] 분석 표에 없음")
        else:
            r = r.iloc[0]
            print("  [시스템] 참가지역:", repr(r.get("allowed_regions")), "확인됨:", r.get("allowed_regions_known"),
                  "| 면허:", repr(r.get("licenses")), "확인됨:", r.get("licenses_known"))
            print("  [시스템] 지역:", r.get("region"), "| 계약:", r.get("contract_method"), "| 실적:", r.get("perf_limit"),
                  "| PQ:", r.get("pq"), "| 지명:", r.get("designated"))
            print("  [시스템] 제한사유:", analysis.limit_reasons(df[df["bid_no"] == no]).iloc[0]
                  if hasattr(analysis, "limit_reasons") else "-")
            print("  [시스템] 참가 가능:", bool(analysis.eligible(df[df["bid_no"] == no]).iloc[0])
                  if hasattr(analysis, "eligible") else "-")
        chk = db.query_df("SELECT * FROM limit_checks WHERE bid_no = :b", {"b": no})
        print("  [시스템] 재확인 기록:", chk.to_dict("records"))
    except Exception as e:  # noqa: BLE001
        print("  [시스템] 판단 출력 실패:", e)


def region_selftest(n: int = 3) -> None:
    """지역제한이 '확실히' 있는 최근 공고(날짜별 수집으로 참가지역이 들어온 공고)를 골라 공고번호 조회도 같은 결과인지 확인."""
    q = db.query_df("""SELECT r.bid_key, COUNT(*) AS n FROM regions r JOIN bids b ON b.bid_key = r.bid_key
                       WHERE b.notice_dt >= :d GROUP BY r.bid_key ORDER BY r.bid_key DESC LIMIT :n""",
                    {"d": (pd.Timestamp.now() - pd.Timedelta(days=10)).strftime("%Y-%m-%d"), "n": n})
    print(f"지역제한 확실한 공고 {len(q)}건으로 공고번호 조회 시험")
    for k, cnt in zip(q["bid_key"], q["n"]):
        no, o = k.rsplit("-", 1)
        print(f"\n[{k}] DB에 저장된 참가지역 {cnt}건")
        for div in ("2", "1", "3"):
            try:
                items, total = api_client.call("regions", {"inqryDiv": div, "bidNtceNo": no, "bidNtceOrd": o}, rows=100)
                mine = [x for x in items if str(x.get("bidNtceNo")) == no]
                print(f"  inqryDiv={div}: 응답 {len(items)}건 · 이 공고 {len(mine)}건",
                      json.dumps(mine[:2], ensure_ascii=False)[:400] if mine else "")
            except Exception as e:  # noqa: BLE001
                print(f"  inqryDiv={div}: 오류 {str(e)[:150]}")


def d2b_selftest(n: int = 4) -> None:
    """국방 10억 미만 공사 공고 몇 건의 상세에서 지역제한(areaLmttList)이 실제로 오는지, 우리 시스템 판단은 어떤지."""
    from datetime import date, timedelta

    import d2b
    lst, _ = d2b.call(d2b.BID, "getFcltyCmpetBidPblancList",
                      {"anmtDateBegin": d2b._d(date.today() - timedelta(days=20)), "anmtDateEnd": d2b._d(date.today())},
                      rows=200)
    small = [x for x in lst if (d2b._num(x.get("baseAmnt")) or 0) < 1.1e9]
    big = [x for x in lst if (d2b._num(x.get("baseAmnt")) or 0) >= 1.1e9]
    print(f"국방 공고 최근 20일 {len(lst)}건 (10억 미만 {len(small)} · 이상 {len(big)})")
    import analysis
    df = analysis.load_dataset()
    for x in small[:n] + big[:2]:
        p_ = {k: x.get(k) for k in ("pblancYear", "pblancSeCode", "pblancNo", "pblancOdr", "cntrwkNo", "orntCode")}
        try:
            det = (d2b.call(d2b.BID, "getFcltyCmpetBidPblancDetail", p_)[0] or [{}])[0]
        except Exception as e:  # noqa: BLE001
            print("  상세 오류", str(e)[:120])
            continue
        if x is small[0]:
            print("  [목록 항목 키]", sorted(x.keys()))
            print("  [상세 요청]", p_)
            try:
                import requests
                from config import load_settings as _ls
                rr = requests.get(f"{d2b.BID}/getFcltyCmpetBidPblancDetail",
                                  params={"serviceKey": _ls()["service_key"], "type": "json", "_type": "json",
                                          "pageNo": 1, "numOfRows": 10, **{k: v for k, v in p_.items() if v}}, timeout=40)
                print("  [상세 원본]", rr.text[:1500].replace(_ls()["service_key"], "***"))
            except Exception as e:  # noqa: BLE001
                print("  [상세 원본 오류]", e)
        print("  [상세 항목 수]", len(det), sorted(det.keys())[:60])
        key = d2b.keys(x)[0] if hasattr(d2b, "keys") else ""
        print(f"\n[{x.get('cntrwkNm')}] 기초 {d2b._num(x.get('baseAmnt')) or 0:,.0f} · 공사지역 {det.get('cntrwkLc') or det.get('lc')}")
        print("  areaLmttList:", repr(det.get("areaLmttList"))[:300], "| lcnsLmttList:", repr(det.get("lcnsLmttList"))[:200])
        print("  지역관련 항목:", {k: v for k, v in det.items() if any(h in k.lower() for h in ("area", "rgn", "lc", "lmt"))
                              and v not in ("", None)})
        r = df[df["bid_key"].astype(str).str.startswith(str(key).rsplit("-", 1)[0])] if key else df.iloc[0:0]
        if len(r):
            r0 = r.iloc[0]
            print("  [시스템] 참가지역:", repr(r0.get("allowed_regions")), "확인됨:", r0.get("allowed_regions_known"),
                  "| 참가 가능:", bool(analysis.eligible(r.head(1)).iloc[0]))
        else:
            print("  [시스템] 저장 안 됨(우리 업종 아님 또는 아직 수집 전)")


def eligibility_summary() -> None:
    """개찰 전·우리 업종 공고가 어떤 이유로 빠지는지 (넣을 수 있는 공고를 잘못 버리지 않는지 점검)."""
    import analysis
    df = analysis.load_dataset()
    now = pd.Timestamp.now()
    up = analysis.apply_filters(df[df["open_date"] >= now], keywords=analysis.company_keywords())
    ok = analysis.eligible(up)
    reasons = analysis.limit_reasons(up)
    reg = db.company()["region"] or "울산"
    print(f"개찰 전 우리 업종 공고 {len(up)}건 → 참가 가능 {int(ok.sum())}건 · 제외 {int((~ok).sum())}건")
    ex = up[~ok].copy()
    ex["사유"] = reasons[~ok].replace("", np.nan)
    allowed = ex["allowed_regions"].fillna("")
    ex.loc[ex["사유"].isna() & (allowed != "") & ~allowed.str.contains(reg, regex=False), "사유"] = "지역제한(다른 지역)"
    ex.loc[ex["사유"].isna() & ex["method"].fillna("").str.contains("수의시담"), "사유"] = "수의시담"
    ex.loc[ex["사유"].isna() & ~ex["allowed_regions_known"].astype(bool), "사유"] = "지역정보 아직 없음(현장이 다른 지역)"
    ex["사유"] = ex["사유"].fillna("면허 불일치/기타")
    for why, g in ex.groupby(ex["사유"].str.split(" · ").str[0]):
        print(f"\n[{why}] {len(g)}건 — 예:")
        for r in g.sort_values("open_date").head(6).itertuples():
            print(f"   · {str(r.name)[:40]} | {str(r.org)[:16]} | 지역 {str(r.allowed_regions or '-')[:20]} | "
                  f"면허 {str(r.licenses or '-')[:40]} | {str(r.contract_method or '')[:8]} | {r.bid_no}")
    lp = analysis.lowest_price(up[ok])
    print(f"\n참가 가능 중 최저가 내역서 입찰 {int(lp.sum())}건, ⭐ 후보 계산은 사이트에서")


def deep(no: str) -> None:
    """공고 하나 집중 분석 (공개 공고 정보만 — 회사 투찰 내용은 출력하지 않음)."""
    import analysis
    df = analysis.load_dataset()
    rows = df[df["bid_no"] == no]
    if rows.empty:
        print(f"{no}: 분석 표에 없음")
        return
    r = rows.iloc[0]
    print(f"\n######## 집중 분석: {r['name']} ({no}) ########")
    for k in ("org", "demand_org", "region", "contract_method", "method", "open_dt", "close_dt", "est_price", "base_amt",
              "lower_rate", "a_value", "pure_cost", "range_begin", "range_end", "joint_duty", "joint_rate", "detail_bid",
              "ability_list", "allowed_regions", "licenses", "participants"):
        if k in r.index:
            print(f"  {k}: {r[k]}")
    print("  참가지역 표시:", analysis.region_label(r), "| 참가 가능:", bool(analysis.eligible(rows.head(1)).iloc[0]),
          "| 제한사유:", analysis.limit_reasons(rows.head(1)).iloc[0] or "-")
    print("  적격심사 자가진단:", analysis.qual_check(r))
    print("  같은 유형(지역범위·계약방식·금액대) 보통 참가:", analysis.expected_competition(df, r), "| 유형:", analysis._comp_group(r))
    kw = analysis.bid_keywords(r)
    # 지역의무공동도급·큰 금액 공고는 실적·협정 문턱 때문에 참가가 적다는 대표 의견 → 과거 실제 참가 수 확인
    done_all = df[df["participants"] > 0]
    amt_all = done_all["est_price"].fillna(done_all["base_amt"] / 1.1)
    jd = done_all[(done_all["joint_duty"].fillna("") == "Y") & (amt_all >= 1e9)]
    if len(jd):
        loc = jd[jd["region"].fillna("").str.contains("울산", regex=False)]
        print(f"  과거 '지역의무공동도급 + 추정 10억↑' 공고 {len(jd)}건 참가 중앙 {jd['participants'].median():.0f}곳 "
              f"(25~75%: {jd['participants'].quantile(.25):.0f}~{jd['participants'].quantile(.75):.0f}) · "
              f"그중 울산 현장 {len(loc)}건 참가 중앙 {loc['participants'].median() if len(loc) else float('nan'):.0f}곳")
    big = done_all[(amt_all >= 1e9) & (amt_all < 5e9) & done_all["region"].fillna("").str.contains("울산", regex=False)]
    if len(big):
        print(f"  과거 울산 현장 추정 10~50억 공고 {len(big)}건 참가 중앙 {big['participants'].median():.0f}곳")
    # 비교 공고 단계별 사정율 분포
    for name, h in analysis.tiers(df, r, kw):
        s_ = h["sajung"].dropna()
        w_ = (h["winner_sajung"] - h["sajung"]).dropna()
        if len(s_):
            print(f"  [{name}] {len(s_)}건 · 실제 사정율 10/25/50/75/90% = "
                  + " / ".join(f"{s_.quantile(q):.3f}" for q in (.1, .25, .5, .75, .9))
                  + f" · 낙찰구간 폭 중앙 {w_[w_ >= 0].median():.4f}%p · 참가 중앙 {h['participants'].median():.0f}")
    if pd.notna(r.get("base_amt")) and pd.notna(r.get("lower_rate")):
        # 사이트·텔레그램과 똑같은 최종 추천 (기본 방식 + 이전 추천 유지 규칙) — 대표에게 알려줄 숫자는 이것 하나
        hist = analysis.pick_history()
        prev = analysis.prev_pick(hist, r["bid_key"])
        fin = analysis.pick_bid(df, r, kw, prev=prev)
        print(f"\n  ★ 최종 추천(사이트·알림과 같음): 방식 {analysis.STRATEGIES[analysis.current_strategy()]} · "
              f"사정율 {fin['사정율']:.2f}% · 낙찰확률 {fin.get('낙찰확률')}% · 이전 추천 유지: {fin.get('이전 추천 유지')}")
        for d_, s_h, _, p_h in hist.get(r["bid_key"], []):
            print(f"     기록 {d_}: 사정율 {s_h:.2f}% (확률 {p_h}%)")
        print("  (아래는 참고용 비교 — 대표에게 따로 추천하지 않음)")
        for mode in ("blend", "smooth30", "mean_sajung"):
            pk = analysis.pick_bid(df, r, kw, mode=mode)
            if pk:
                print(f"\n  ▶ 방식 {analysis.STRATEGIES[mode]}: 사정율 {pk['사정율']:.3f}% · 투찰금액 {pk['투찰금액']:,}원 · "
                      f"낙찰확률 {pk.get('낙찰확률')}% · 무작위 대비 {pk.get('무작위 대비')} · 신뢰도 {pk['신뢰도']}")
                for c in pk.get("후보", [])[:3]:
                    print("     후보:", c)
                if mode == "blend":
                    for x in analysis.evidence_lines(pk)[:8]:
                        print("     ·", x)
        # 참가가 적을 때(50~250곳) 과거 공고만으로 계산한 추천 — 이 공고처럼 문턱이 있는 경우 대비
        h0 = analysis._context(df, kw, db.company()["region"])["ind"]   # 참가 수로 거르기 전 같은 업종 전체
        for lo_, hi_ in ((50, 250), (100, 400)):
            hh = h0[h0["participants"].between(lo_, hi_)]
            if analysis.n_windows(hh) >= 20:
                for wd in (None, 0.3):
                    cv = analysis.win_curve(hh, width=wd)
                    pts = analysis.best_points(cv, top=3)
                    if pts:
                        p0 = pts[0]
                        amt = analysis.bid_amount(r["base_amt"], p0["사정율"], r["lower_rate"], r["a_value"] or 0)
                        print(f"\n  ▶ 참가 {lo_}~{hi_}곳 공고 {len(hh)}건 기준{' (넓게 평활)' if wd else ''}: 사정율 "
                              f"{p0['사정율']:.3f}% · 투찰금액 {amt:,}원 · 과거 낙찰확률 {p0['낙찰확률']:.2f}% · 다른 후보 "
                              + ", ".join(f"{x['사정율']:.2f}%({x['낙찰확률']:.2f}%)" for x in pts[1:]))
                s_ = hh["sajung"].dropna()
                print(f"     실제 사정율 10/25/50/75/90% = " + " / ".join(f"{s_.quantile(q):.3f}" for q in (.1, .25, .5, .75, .9))
                      + f" · 낙찰구간 폭 중앙 {(hh['winner_sajung'] - hh['sajung']).clip(lower=0).median():.4f}%p")
        try:
            rk = analysis.load_ranks()
            lab, comp = analysis.likely_competitors(rk, r, df)
            if len(comp):
                comp = comp.copy()
                for c in comp.columns:
                    if "업체" in c:
                        comp[c] = comp[c].map(lambda s: str(s)[:1] + "○○○")
                print(f"\n  예상 경쟁사 ({lab}) — 이름 가림")
                print(comp.head(8).to_string(index=False))
        except Exception as e:  # noqa: BLE001
            print("  경쟁사 분석 실패:", e)
    else:
        print("  기초금액(또는 하한율) 미공개 → 추천 금액은 공개 후 계산")


def score(no: str, picks: list[float]) -> None:
    """개찰 결과 채점 — DB 를 거의 쓰지 않고 API 로 바로 확인 (무료 전송량 절약).
    추천 사정율들이 낙찰구간 안/위/하한 미달인지, 가상 순위가 몇 위인지."""
    import math
    import collector
    s = load_settings()
    bp = {"bidNtceNo": no}
    if s["inqry_div_bidno"].get("base_amount"):
        bp["inqryDiv"] = s["inqry_div_bidno"]["base_amount"]
    ba = api_client.call("base_amount", bp, rows=10)[0]
    b = next((row for tbl, row in collector.map_base(ba[0]) if tbl == "base_amounts"), None) if ba else None
    base = b and b.get("base_amt")
    a_val = (b or {}).get("a_value") or 0
    params = {"bidNtceNo": no, "bidNtceOrd": "000"}
    div = s["inqry_div_bidno"].get("ranks")
    if div:
        params["inqryDiv"] = div
    rows = [collector.map_rank(no, r) for r in api_client.call_all("ranks", params)]
    ranked = sorted([r for r in rows if r["rank"] > 0 and r["amount"]], key=lambda r: r["rank"])
    print("######## 채점 ########")   # 공개 로그: 공고번호·금액·순위는 남기지 않음
    print(f"  개찰순위 줄 {len(rows)} · 순위 있는 업체 {len(ranked)} · 기초금액 확인 {'예' if base else '아니오'}")
    if not ranked or not base:
        print("  아직 결과가 없거나 기초금액을 못 찾음")
        return
    top = ranked[0]
    plan = top["amount"] / top["rate"] * 100 if top["rate"] else None
    lr = 88.745
    actual = plan / base * 100
    floor = (plan - a_val) * lr / 100 + a_val
    win_s = ((top["amount"] - a_val) / (lr / 100) + a_val) / base * 100
    print(f"  참가 {len(rows)}곳 · 실제 사정율 {actual:.4f}% · 1순위가 노린 사정율(환산) {win_s:.4f}% · 낙찰구간 폭 {win_s - actual:.4f}%p")
    amts = sorted(r["amount"] for r in ranked)
    for sj in picks:
        amt = math.ceil((base * sj / 100 - a_val) * lr / 100 + a_val)
        if amt < floor:
            res = f"하한 미달 (실제보다 {actual - sj:.3f}%p 낮음)"
        else:
            vr = 1 + sum(1 for x in amts if x < amt)
            # 공개 로그라 순위 숫자는 남기지 않음 (비율·%p만)
            res = ("🏆 1순위" if vr == 1 else "1순위보다 높음") + f" (실제보다 {sj - actual:+.3f}%p)"
        print(f"  추천 {sj:.2f}% → {res}")
    biz = (db.company().get("bizno") or "").replace("-", "")
    ours = next((r for r in rows if (r["bizno"] or "").replace("-", "") == biz and biz), None)
    if ours:
        os_ = ((ours["amount"] - a_val) / (lr / 100) + a_val) / base * 100
        print(f"  우리 실제 투찰: 실제 사정율보다 {os_ - actual:+.3f}%p")
    else:
        print("  우리 회사 투찰 줄 없음")


def pick_stats() -> None:
    """추천 사정율이 왜 높게 나오는지 — 합계·중앙값만 출력 (공고번호·금액 없음)."""
    import analysis
    pl = db.query_df("SELECT bid_key, day, sajung FROM pick_log WHERE day >= :d",
                     {"d": (pd.Timestamp.now() - pd.Timedelta(days=21)).strftime("%Y-%m-%d")})
    print("######## 추천 사정율 추이 (날짜별: 건수 · 중앙값 · 100.8% 이상 비율) ########")
    for d, g in pl.groupby("day"):
        print(f"  {d}: {len(g)}건 · 중앙 {g['sajung'].median():.2f}% · 100.8↑ {(g['sajung'] >= 100.8).mean() * 100:.0f}%")
    df = analysis.load_dataset()
    now = pd.Timestamp.now()
    t = analysis.apply_filters(df[(df["open_date"] >= now) & df["base_amt"].notna() & df["lower_rate"].notna()],
                               keywords=analysis.company_keywords(), eligible_only=True)
    t = t[~analysis.lowest_price(t)]
    rows = []
    for _, r in t.iterrows():
        kw = analysis.bid_keywords(r)
        tl = analysis.tiers(df, r, kw)
        h0 = tl[0][1]
        bl = analysis.pick_bid(df, r, kw, mode="blend")
        nat = analysis._pick_from_curve(analysis.win_curve(h0))
        rows.append({"blend": bl["사정율"] if bl else None, "national": nat, "tiers": len(tl),
                     "n0": analysis.n_windows(h0), "med_actual": h0["sajung"].median(),
                     "med_gap": (h0["winner_sajung"] - h0["sajung"]).median(),
                     "med_part": h0["participants"].median(),
                     "d2b_share": h0["bid_key"].astype(str).str.startswith("D2B").mean() * 100})
    x = pd.DataFrame(rows)
    print(f"\n######## 지금 개찰 전 공고 {len(x)}건 (금액 계산 가능) ########")
    if len(x):
        print(x.describe().round(3).to_string())
    # 비교 자료(전국 같은 업종)에서 실제 사정율·낙찰구간이 최근에 바뀌었나
    ind = analysis._context(df, analysis.company_keywords(), db.company()["region"])["ind"]
    ind = ind[ind["sajung"].notna()]
    for lab, g in (("최근 30일", ind[ind["open_date"] >= now - pd.Timedelta(days=30)]),
                   ("30~120일 전", ind[(ind["open_date"] < now - pd.Timedelta(days=30)) & (ind["open_date"] >= now - pd.Timedelta(days=120))]),
                   ("120일 이전", ind[ind["open_date"] < now - pd.Timedelta(days=120)])):
        gap = (g["winner_sajung"] - g["sajung"])
        print(f"  [{lab}] {len(g)}건 · 실제 중앙 {g['sajung'].median():.3f} · 낙찰구간 중앙 {gap.median():.4f}%p · "
              f"구간 0.1%p 넘음 {(gap > 0.1).mean() * 100:.1f}% · 참가 중앙 {g['participants'].median():.0f} · "
              f"국방 {g['bid_key'].astype(str).str.startswith('D2B').mean() * 100:.0f}%")


def my_last(n: int = 10) -> None:
    """최근 결과 나온 우리 투찰 — 공개 로그용: 공고번호·금액·순위 없이 %p·결과 구분만."""
    import analysis
    df = analysis.load_dataset()
    mb = analysis.my_bids_view(df)
    if mb.empty:
        print("우리 투찰 기록 없음")
        return
    mb = mb[mb["sajung"].notna()].sort_values("open_date", ascending=False).head(n)
    print(f"######## 최근 결과 나온 우리 투찰 {len(mb)}건 (금액·순위 없이) ########")
    # my_bids_view: sajung = 우리 투찰 사정율, sajung_bid = 그 공고의 실제 사정율
    a_ = mb["a_value"].fillna(0)
    lr_ = mb["lower_rate"] / 100
    actual = mb["sajung_bid"] if "sajung_bid" in mb else pd.Series(np.nan, index=mb.index)
    rec = ((pd.to_numeric(mb["rec_amount"], errors="coerce") - a_) / lr_ + a_) / mb["base_amt"] * 100

    def cat(x: str) -> str:   # 공개 로그: 순위 숫자는 남기지 않음
        x = str(x)
        return x if not x.endswith("위") or "1순위" in x else "1순위보다 높음"
    for i, r in mb.iterrows():
        a = actual[i]
        print(f"  - {r['open_date']:%m/%d} · 참가 {r.get('participants', np.nan):.0f} · 결과 {cat(r['결과'])} · "
              f"우리−실제 {r['sajung'] - a:+.3f}%p · 1순위−실제 {r['winner_sajung'] - a:+.4f}%p"
              + ("" if pd.isna(rec[i]) else f" · 추천−실제 {rec[i] - a:+.3f}%p"))

def check_first() -> None:
    """'1순위'로 판정된 우리 투찰이 진짜인지 점검 — 참/거짓·종류만 출력 (금액·이름·공고번호 없음)."""
    import analysis
    df = analysis.load_dataset()
    mb = analysis.my_bids_view(df)
    x = mb[mb["결과"].astype(str).str.contains("1순위|낙찰")]
    print(f"######## 1순위·낙찰 판정 {len(x)}건 점검 ########")
    biz = (db.company().get("bizno") or "").replace("-", "")
    for _, r in x.iterrows():
        k = str(r["bid_key"])
        print(f"  - 종류 {'국방' if k.startswith('D2B') else '나라장터'} · 개찰 {r['open_date']:%m/%d} · 결과 {r['결과']} · "
              f"순위기록 {r.get('my_rank')} · 금액출처 {r.get('amount_source')} · 참가(개찰) {r.get('participants_open')} · "
              f"참가(최종) {r.get('participants_final')} · 1순위금액 있음 {pd.notna(r.get('first_amt'))} · "
              f"우리금액≤1순위금액 {bool(pd.notna(r.get('first_amt')) and r['amount'] <= r['first_amt'])} · "
              f"1순위가 우리 {str(r.get('first_bizno') or '').replace('-', '') == biz} · "
              f"낙찰자가 우리 {str(r.get('winner_bizno') or '').replace('-', '') == biz} · 낙찰자 있음 {bool(r.get('winner'))}")


def tally() -> None:
    """우리 실제 투찰 vs 분석(추천) 금액: 1순위·10위 안 건수만 (합계만 출력)."""
    import analysis
    df = analysis.load_dataset()
    mb = analysis.my_bids_view(df)
    mb = mb[~mb["결과"].isin(["개찰 전", "결과 대기"])]
    rk = analysis._ranks_for(mb["bid_key"])
    amounts = {k: np.sort(g["amount"].values) for k, g in rk.groupby("bid_key")} if len(rk) else {}
    a_ = mb["a_value"].fillna(0)
    lr_ = mb["lower_rate"] / 100
    floor = (mb["plan_price"] - a_) * lr_ + a_

    def vrank(k, amt, fl):
        comp = amounts.get(k)
        if comp is None or not len(comp) or pd.isna(amt):
            return None
        if pd.notna(fl) and amt < fl:
            return 0          # 하한 미달
        return 1 + int((comp < amt).sum())
    real = [r if pd.notna(r) else vrank(k, a, f) for k, r, a, f in zip(mb["bid_key"], mb["my_rank"], mb["amount"], floor)]
    rec = [vrank(k, a, f) for k, a, f in zip(mb["bid_key"], pd.to_numeric(mb["rec_amount"], errors="coerce"), floor)]
    def cnt(lst):
        v = [x for x in lst if x is not None and not pd.isna(x)]
        return len(v), sum(1 for x in v if x == 1), sum(1 for x in v if 1 <= x <= 10), sum(1 for x in v if x == 0)
    n1, f1, t1, u1 = cnt(real)
    n2, f2, t2, u2 = cnt(rec)
    print("######## 합계 ########")
    print(f"  실제 투찰: 확인 {n1}건 · 1순위 {f1} · 10위 안 {t1} · 하한 미달/순위 없음 {u1}")
    print(f"  분석 금액대로였다면: 확인 {n2}건 · 1순위 {f2} · 10위 안 {t2} · 하한 미달 {u2}")
    # 다른 방법으로 다시 확인: 예정가격 사정율 ≤ 분석 사정율 < 1순위 사정율 이면 1순위
    rec_s = ((pd.to_numeric(mb["rec_amount"], errors="coerce") - a_) / lr_ + a_) / mb["base_amt"] * 100
    act, win = mb["sajung_bid"], mb["winner_sajung"]
    ok = rec_s.notna() & act.notna() & win.notna()
    first2 = ok & (rec_s >= act) & (rec_s < win)
    print(f"  (사정율로 다시 확인) 분석 금액: 비교 가능 {int(ok.sum())}건 · 1순위 {int(first2.sum())} · "
          f"하한 미달 {int((ok & (rec_s < act)).sum())}")
    pl = db.query_df("SELECT bid_key, day, at FROM pick_log")
    pl["no"] = pl["bid_key"].str.rsplit("-", n=1).str[0]
    for i in mb.index[[x == 1 for x in rec]]:
        d = pl[pl["no"] == mb.at[i, "bid_no"]]
        print(f"   · 추천 기록 {len(d)}회 · 첫 기록 {d['at'].min()} · 마지막 기록 {d['at'].max()} · 개찰 {mb.at[i, 'open_date']} · "
              f"마지막 기록이 개찰 전 {bool(len(d) and pd.Timestamp(d['at'].max()) < mb.at[i, 'open_date'])}")
        print(f"   · 1순위 판정 건: 종류 {'국방' if str(mb.at[i, 'bid_key']).startswith('D2B') else '나라장터'} · "
              f"예정가격 있음 {pd.notna(mb.at[i, 'plan_price'])} · 사정율 확인 {bool(first2.get(i, False))} · "
              f"분석−실제 {rec_s[i] - act[i]:+.4f}%p · 1순위−분석 {win[i] - rec_s[i]:+.4f}%p")


def find(text: str) -> None:
    """공고명으로 찾아 분석 상태 확인 — 금액 없이 상태만."""
    import analysis
    df = analysis.load_dataset()
    m = df[df["name"].fillna("").str.contains(text, regex=False)]
    print(f"######## '{text}' 공고 {len(m)}건 ########")
    if m.empty:
        return
    ok = analysis.eligible(m)
    why = analysis.limit_reasons(m)
    hist = analysis.pick_history()
    lp = analysis.lowest_price(m)
    kw = analysis.company_keywords()
    inkw = analysis.apply_filters(m, keywords=kw)["bid_key"]
    for i, r in m.iterrows():
        print(f"  - {r['bid_key']} | {str(r['name'])[:40]} | 개찰 {r['open_date']} | 우리 업종 {r['bid_key'] in set(inkw)} | "
              f"참가 가능 {bool(ok[i])} | 제외 사유 '{why[i]}' | 지역 '{r.get('allowed_regions')}' (확인 {r.get('allowed_regions_known')}) | "
              f"면허 '{str(r.get('licenses'))[:40]}' | 추정가격 있음 {pd.notna(r.get('est_price'))} | "
              f"기초금액 공개 {pd.notna(r.get('base_amt_notice'))} | 하한율 {r.get('lower_rate')} | 최저가 {bool(lp.get(i, False))} | "
              f"추천 기록 {len(hist.get(r['bid_key'], []))}회 (같은 공고번호 전체 {sum(len(v) for k, v in hist.items() if k.rsplit('-', 1)[0] == r['bid_no'])}회) | "
              f"공고일 {r.get('notice_dt')} | 결과 있음 {pd.notna(r.get('sajung'))}")


def local_curve() -> None:
    """울산(우리 지역) 지역제한 공고·전국 같은 업종: 사정율별로 과거에 1순위가 됐을 공고 수 (합계만)."""
    import analysis
    df = analysis.load_dataset()
    reg = db.company()["region"] or "울산"
    ctx = analysis._context(df, analysis.company_keywords(), reg)
    grid = [99.0, 99.3, 99.5, 99.7, 99.9, 100.0, 100.2, 100.4, 100.5, 100.6, 100.7, 100.8, 100.9, 100.93, 101.0,
            101.1, 101.2, 101.4, 101.6]
    for lab, h in ((f"{reg} 지역제한 공고", ctx["loc"]), ("전국 같은 업종", ctx["ind"])):
        h = h[h["sajung"].notna() & h["winner_sajung"].notna() & (h["winner_sajung"] >= h["sajung"])]
        a, b = h["sajung"].to_numpy(), h["winner_sajung"].to_numpy()
        n = len(h)
        print(f"######## {lab} {n:,}건 · 참가 중앙 {h['participants'].median():.0f}곳 · 실제 사정율 중앙 {np.median(a):.3f}% ########")
        print("  사정율   1순위 됐을 공고   (비율)    하한 미달 비율")
        for g in grid:
            w = int(((a <= g) & (g < b)).sum())
            print(f"  {g:7.2f}%  {w:6d}건        {w / n * 100:5.2f}%    {(a > g).mean() * 100:5.1f}%")


if __name__ == "__main__":
    if sys.argv[1:] and sys.argv[1].strip().upper().startswith("DEEP:"):
        load_settings()
        for x in sys.argv[1].split(":", 1)[1].replace(",", " ").split():
            deep(x.strip())
        sys.exit(0)
    if sys.argv[1:] and sys.argv[1].strip().upper() == "ELIG":
        load_settings()
        eligibility_summary()
        sys.exit(0)
    if sys.argv[1:] and sys.argv[1].strip().upper().startswith("SCORE:"):
        load_settings()
        parts = sys.argv[1].split(":")[1:]
        score(parts[0].strip(), [float(x) for x in parts[1:]] or [100.0])
        sys.exit(0)
    if sys.argv[1:] and sys.argv[1].strip().upper().startswith("FIND:"):
        load_settings()
        find(sys.argv[1].split(":", 1)[1].strip())
        sys.exit(0)
    if sys.argv[1:] and sys.argv[1].strip().upper() == "LOCALCURVE":
        load_settings()
        local_curve()
        sys.exit(0)
    if sys.argv[1:] and sys.argv[1].strip().upper() == "D2BBASE":
        load_settings()
        import analysis
        _df = analysis.load_dataset()
        _now = pd.Timestamp.now()
        _u = _df[_df["bid_key"].astype(str).str.startswith("D2B") & (_df["open_date"] >= _now)]
        _e = _u[analysis.eligible(_u)] if len(_u) else _u
        print(f"개찰 전 국방 공고 {len(_u)}건 · 그중 참가 가능 {len(_e)}건 · 기초금액 있음 {int(_e['base_amt_notice'].notna().sum())}건 · "
              f"하한율 있음 {int(_e['lower_rate'].notna().sum())}건")
        _pl = analysis.pick_history()
        print(f"참가 가능 국방 공고 중 추천 기록 있음 {sum(1 for k in _e['bid_key'] if _pl.get(k))}건")
        sys.exit(0)
    if sys.argv[1:] and sys.argv[1].strip().upper() == "TALLY":
        load_settings()
        tally()
        sys.exit(0)
    if sys.argv[1:] and sys.argv[1].strip().upper() == "CHECKFIRST":
        load_settings()
        check_first()
        sys.exit(0)
    if sys.argv[1:] and sys.argv[1].strip().upper() == "MYLAST":
        load_settings()
        my_last()
        sys.exit(0)
    if sys.argv[1:] and sys.argv[1].strip().upper() == "PICKSTATS":
        load_settings()
        pick_stats()
        sys.exit(0)
    if sys.argv[1:] and sys.argv[1].strip().upper() == "KEPCO":
        load_settings()
        print("한전 마지막으로 받은 때:", db.get_kv("kepco_fetched_at"))
        print("한전 마지막 결과:", db.get_kv("kepco_fetch_result"))
        print(db.query_df("SELECT COUNT(*) AS 공고, MAX(notice_dt) AS 최근공고일 FROM kepco_bids").to_string(index=False))
        sys.exit(0)
    if sys.argv[1:] and sys.argv[1].strip().upper() == "D2BTEST":
        load_settings()
        d2b_selftest()
        sys.exit(0)
    load_settings()
    if sys.argv[1:] and sys.argv[1].strip().upper() == "REGIONTEST":
        region_selftest()
        sys.exit(0)
    for a in sys.argv[1:]:
        for x in a.replace(",", " ").split():
            n, _, o = x.partition("-")
            inspect(n.strip(), o.strip() or "000")
