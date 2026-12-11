"""전문가 분석 보고 (발주처·예가·경쟁사·참가업체) — 낙찰에 쓸 수 있는 규칙이 있는지 '미래 정보 없이' 확인.

공개 실행 기록에 남으므로 합계·통계만 출력하고, 경쟁사 이름은 가려서(첫 글자만) 출력.
사용: python expert_report.py
"""
import numpy as np
import pandas as pd

import analysis
import db

pd.set_option("display.width", 250)
pd.set_option("display.max_columns", 30)


def mask(name) -> str:
    s = str(name or "")
    return (s[:1] + "○" * min(4, max(len(s) - 1, 1))) if s else "-"


def eligible_done(df: pd.DataFrame) -> pd.DataFrame:
    d = df[df["sajung"].notna() & df["open_date"].notna() & df["sajung"].between(97, 103)]
    return analysis.apply_filters(d, keywords=analysis.company_keywords(), eligible_only=True).sort_values("open_date")


def section(title: str) -> None:
    print("\n" + "=" * 8 + f" {title} " + "=" * 8)


# ---------------- 1. 발주처 분석 ----------------
def org_analysis(done: pd.DataFrame) -> None:
    section("1. 발주처 분석: 기관마다 사정율 습관이 있나")
    g_med = done["sajung"].median()
    t = done.groupby("org").agg(공고=("sajung", "size"), 사정율중앙=("sajung", "median"),
                                사분위폭=("sajung", lambda x: x.quantile(.75) - x.quantile(.25)),
                                참가중앙=("participants", "median"))
    t = t[t["공고"] >= 8].sort_values("공고", ascending=False)
    t["전체대비"] = (t["사정율중앙"] - g_med).round(3)
    print(f"우리 참가 가능 개찰 공고 {len(done):,}건 · 전체 사정율 중앙 {g_med:.3f}% · 8건 이상 기관 {len(t)}곳")
    print(t.head(15).round(3).to_string())
    # 예측 시험: 그 공고 이전 같은 기관 중앙값 vs 이전 전체 중앙값 — 어느 쪽이 실제에 더 가까웠나
    errs_org, errs_all, n = [], [], 0
    hist_all = []
    by_org: dict = {}
    for r in done.itertuples():
        prev_org = by_org.get(r.org, [])
        if len(prev_org) >= 5 and len(hist_all) >= 50:
            errs_org.append(abs(r.sajung - np.median(prev_org[-30:])))
            errs_all.append(abs(r.sajung - np.median(hist_all[-300:])))
            n += 1
        by_org.setdefault(r.org, []).append(r.sajung)
        hist_all.append(r.sajung)
    if n:
        eo, ea = np.median(errs_org), np.median(errs_all)
        better = np.mean(np.array(errs_org) < np.array(errs_all)) * 100
        print(f"\n예측 시험 {n}건: 같은 기관 과거 중앙 오차 {eo:.3f}%p vs 전체 과거 중앙 오차 {ea:.3f}%p "
              f"(기관 쪽이 더 가까운 경우 {better:.0f}%)")
        print("→ 해석: 기관 오차가 확실히 작으면 '기관 습관'이 있음. 비슷하면 사정율은 기관과 상관없이 추첨으로 정해짐.")


# ---------------- 2. 예가 분석 ----------------
def prelim_analysis(done: pd.DataFrame) -> None:
    section("2. 예가 분석: 15개 예비가격 중 어떤 위치가 뽑히나")
    keys = list(done["bid_key"])
    pp = analysis._prelim(keys)
    if pp.empty:
        print("예비가격 상세 없음")
        return
    base = done.set_index("bid_key")["base_amt"]
    pp = pp[pp["price"] > 0].copy()
    pp["base"] = pp["bid_key"].map(base)
    pp = pp[pp["base"] > 0]
    pp["pct"] = pp["price"] / pp["base"] * 100 - 100
    cnt = pp.groupby("bid_key")["sno"].transform("size")
    pp = pp[cnt == 15]
    pp["가격순위"] = pp.groupby("bid_key")["price"].rank(method="first").astype(int)
    nb = pp["bid_key"].nunique()
    print(f"예비가격 15개가 모두 있는 공고 {nb:,}건 (최근 개찰분)")
    t = pp.groupby("가격순위").agg(뽑힌비율=("drawn", "mean"), 평균위치=("pct", "mean"))
    if "draw_count" in pp and pp["draw_count"].fillna(0).sum() > 0:
        t["업체선택수(평균)"] = pp.groupby("가격순위")["draw_count"].mean().round(1)
    t["뽑힌비율"] = (t["뽑힌비율"] * 100).round(1)
    t["평균위치"] = t["평균위치"].round(3)
    print("가격순위 1 = 15개 중 가장 낮은 예비가격 (균등이면 뽑힌비율 26.7%)")
    print(t.to_string())
    lo = pp[pp["가격순위"] <= 5]["drawn"].mean() * 100
    hi = pp[pp["가격순위"] >= 11]["drawn"].mean() * 100
    print(f"낮은 5개 뽑힌비율 {lo:.1f}% · 높은 5개 {hi:.1f}% (균등 26.7%)")
    # 범위(±2%/±3%)별 실제 사정율 퍼짐
    if "range_begin" in done:
        rng = (done["range_end"].abs().fillna(0) + done["range_begin"].abs().fillna(0)).round(1)
        t2 = done.groupby(rng).agg(공고=("sajung", "size"), 중앙=("sajung", "median"),
                                   표준편차=("sajung", "std"), 하위10=("sajung", lambda x: x.quantile(.1)),
                                   상위90=("sajung", lambda x: x.quantile(.9)))
        print("\n예가 범위(하한~상한 폭 %p)별 실제 사정율")
        print(t2[t2["공고"] >= 10].round(3).to_string())


# ---------------- 3. 경쟁사 분석 ----------------
def competitor_analysis(done: pd.DataFrame) -> None:
    section("3. 경쟁사 분석: 울산 공고에 누가 들어오고 어디에 몰리나")
    region = db.company()["region"] or "울산"
    loc = analysis.local_region_history(done, region)
    rk = analysis.load_ranks(loc["bid_key"])
    if rk.empty:
        print("개찰순위 자료 없음")
        return
    rk = rk[rk["투찰사정율"].notna()]
    nb = rk["bid_key"].nunique()
    print(f"{region} 지역제한 공고 {len(loc):,}건 중 개찰순위(상위 100) 있는 공고 {nb:,}건 · 업체 {rk['bizno'].nunique():,}곳")
    act = loc.set_index("bid_key")["sajung"]
    rk["실제"] = rk["bid_key"].map(act)
    rk["차이"] = rk["투찰사정율"] - rk["실제"]
    g = rk.groupby("bizno").agg(업체=("company", "first"), 등장=("bid_key", "nunique"), 일위=("rank", lambda x: int((x == 1).sum())),
                                십위내=("rank", lambda x: int((x <= 10).sum())), 노린사정율=("투찰사정율", "median"),
                                편차=("투찰사정율", "std"))
    g = g.sort_values("등장", ascending=False)
    g["업체"] = g["업체"].map(mask)
    g["10위내율"] = (g["십위내"] / g["등장"] * 100).round(0)
    print("자주 나오는 업체 (상위 100 안에 든 횟수 기준, 이름 가림)")
    print(g.head(12).round(3).to_string(index=False))
    top = g[g["등장"] >= 10]
    if len(top):
        print(f"10번 이상 나온 업체 {len(top)}곳 · 그중 1위 1번 이상 {int((top['일위'] > 0).sum())}곳 · "
              f"1위 합계 {int(top['일위'].sum())} / 공고 {nb}")
    # 경쟁사 투찰이 몰리는 사정율 (0.05%p 구간) — 몰린 곳 바로 위는 낙찰 구간이 좁음
    bins = np.arange(98.5, 101.55, 0.05)
    h, _ = np.histogram(rk["투찰사정율"], bins=bins)
    share = h / max(h.sum(), 1) * 100
    dens = pd.DataFrame({"구간": [f"{b:.2f}~{b + 0.05:.2f}" for b in bins[:-1]], "투찰비율(%)": share.round(2)})
    a_h, _ = np.histogram(loc["sajung"], bins=bins)
    dens["실제사정율비율(%)"] = (a_h / max(a_h.sum(), 1) * 100).round(2)
    dens["실제/투찰"] = (dens["실제사정율비율(%)"] / dens["투찰비율(%)"].replace(0, np.nan)).round(2)
    mid = dens.iloc[(len(dens) // 2) - 16:(len(dens) // 2) + 16]
    print("\n사정율 구간별: 경쟁사 투찰 비율 vs 실제 사정율이 나온 비율 (실제/투찰 > 1 이면 '덜 붐비는데 자주 나오는 곳')")
    print(mid.to_string(index=False))


# ---------------- 4. 참가업체 수 ----------------
def participant_analysis(done: pd.DataFrame) -> None:
    section("4. 참가업체 수: 경쟁이 적은 공고는 어떤 공고인가")
    amt = done["base_amt"].fillna(done["est_price"])
    region = db.company()["region"] or "울산"
    loc = done["bid_key"].isin(analysis.local_region_history(done, region)["bid_key"])
    t = done.assign(범위=np.where(loc, f"{region} 지역제한", "전국·기타"),
                    금액=pd.cut(amt, [0, 5e7, 1e8, 3e8, 1e9, 1e13], labels=["~5천만", "5천~1억", "1~3억", "3~10억", "10억~"]))
    p = t.groupby(["범위", "금액"], observed=True).agg(공고=("participants", "size"), 참가중앙=("participants", "median"),
                                                    공고당무작위확률=("participants", lambda x: (1 / x[x > 0]).mean() * 100))
    print(p.round(2).to_string())
    print("공고당무작위확률(%) = 아무렇게나 넣어도 1순위가 될 확률. 이 값이 큰 공고일수록 같은 노력으로 더 많이 이김.")
    few = small_org_bids()
    if len(few):
        print(f"\n'소수 참가 기관'으로 제외되는 공고 {len(few)}건 — 기관 목록 (설정의 '참가 가능 기관'으로 되살릴 수 있음)")
        t = few.groupby("org").agg(공고=("bid_key", "size"), 참가중앙=("participants", "median"),
                                   기초중앙_백만=("base_amt", lambda x: x.median() / 1e6),
                                   계약방법=("contract_method", lambda x: x.mode().iat[0] if len(x.mode()) else ""),
                                   공사지역=("region", lambda x: str(x.mode().iat[0])[:12] if len(x.mode()) else ""))
        t["기초중앙_백만"] = t["기초중앙_백만"].round(0)
        print(t.sort_values("공고", ascending=False).head(40).to_string())
        loc = few[few["region"].fillna("").str.contains(db.company()["region"] or "울산", regex=False)]
        print(f"그중 공사지역이 우리 지역인 공고 {len(loc)}건 · 기관:", ", ".join(loc["org"].value_counts().head(15).index))
        print("예시 공고명:", " / ".join(few.sort_values("open_date", ascending=False)["name"].astype(str).str[:30].head(8)))


# ---------------- 5. 적격심사 ----------------
def qualification_analysis(done: pd.DataFrame) -> None:
    section("5. 적격심사: 1순위가 심사에서 떨어지는 공고는?")
    d = done[done["first_won"].notna()].copy()
    if d.empty:
        print("1순위·최종 낙찰자 둘 다 있는 공고 없음")
        return
    d = d[~analysis.lowest_price(d)]
    amt = d["est_price"].fillna(d["base_amt"] / 1.1)
    d["금액"] = pd.cut(amt, [0, 1e8, 3e8, 1e9, 5e9, 1e13], labels=["~1억", "1~3억", "3~10억", "10~50억", "50억~"])
    d["탈락"] = 1 - d["first_won"]
    print(f"1순위·최종 낙찰자 모두 있는 공고 {len(d):,}건 · 1순위가 그대로 낙찰 {d['first_won'].mean() * 100:.1f}%")
    t = d.groupby("금액", observed=True).agg(공고=("탈락", "size"), 일순위탈락률=("탈락", "mean"), 참가중앙=("participants", "median"))
    t["일순위탈락률"] = (t["일순위탈락률"] * 100).round(1)
    print(t.to_string())
    m = d.groupby(d["method"].fillna("?").str.slice(0, 18)).agg(공고=("탈락", "size"), 일순위탈락률=("탈락", "mean"))
    m = m[m["공고"] >= 10]
    m["일순위탈락률"] = (m["일순위탈락률"] * 100).round(1)
    print(m.sort_values("공고", ascending=False).head(10).to_string())
    # 1순위가 떨어졌을 때 최종 낙찰자는 몇 순위였나 (개찰순위가 있는 공고)
    fail = d[d["탈락"] == 1]
    rk = analysis.load_ranks(fail["bid_key"])
    if len(rk):
        wb = fail.set_index("bid_key")["winner_bizno"].astype(str).str.replace("-", "")
        rk["wb"] = rk["bid_key"].map(wb)
        hit = rk[rk["bizno"].astype(str).str.replace("-", "") == rk["wb"]]
        if len(hit):
            print("1순위 탈락 시 최종 낙찰 순위:", hit["rank"].value_counts().sort_index().head(10).to_dict(),
                  f"(중앙 {hit['rank'].median():.0f}위)")
    try:
        lim = float(db.get_kv("qual_max_est", "") or 0) * 1e8   # 설정은 '억' 단위
    except ValueError:
        lim = 0
    if lim:
        over = (amt > lim).mean() * 100
        print(f"회사 적격심사 한도(추정가격 {lim / 1e8:.1f}억) 넘는 공고 비율 {over:.1f}%")


# ---------------- 6. 우리 투찰 성적 (비율·%p만 출력) ----------------
def our_bids_analysis(df: pd.DataFrame) -> None:
    section("6. 우리 투찰: 왜 1순위가 안 됐나 (공고명·금액 없이 비율만)")
    v = analysis.my_bids_view(df)
    if v is None or v.empty:
        print("우리 투찰 기록 없음")
        return
    v = v[~v["bid_key"].astype(str).str.startswith("KEPCO")]
    d = v[v["sajung"].notna() & v["sajung_bid"].notna()].copy()
    print(f"우리 투찰 기록 {len(v)}건 중 실제 사정율까지 나온 공고 {len(d)}건")
    if d.empty:
        return
    d["우리-실제"] = d["sajung"] - d["sajung_bid"]
    has_w = d["winner_sajung"].notna()
    d["결과분류"] = np.where(d["우리-실제"] < 0, "하한 미달(너무 낮게)",
                         np.where(has_w & (d["sajung"] >= d["winner_sajung"]), "가격 밀림(너무 높게)", "1순위 구간"))
    print(d["결과분류"].value_counts().to_string())
    print(f"우리-실제 사정율: 중앙 {d['우리-실제'].median():+.3f}%p · 절대값 중앙 {d['우리-실제'].abs().median():.3f}%p")
    w = d[has_w]
    print(f"낙찰 구간 폭(1순위-실제) 중앙 {(w['winner_sajung'] - w['sajung_bid']).median():.4f}%p · "
          f"밀렸을 때 1순위보다 높았던 정도 중앙 {(w['sajung'] - w['winner_sajung'])[w['sajung'] >= w['winner_sajung']].median():.3f}%p · "
          f"하한 미달일 때 모자랐던 정도 중앙 {(-d['우리-실제'][d['우리-실제'] < 0]).median():.3f}%p")
    rk = pd.to_numeric(d["my_rank"], errors="coerce")
    print("우리 순위 분포:", pd.cut(rk[rk > 0], [0, 1, 3, 10, 50, 100, 1e6],
                                   labels=["1", "2~3", "4~10", "11~50", "51~100", "100~"]).value_counts(sort=False).to_dict(),
          f"(순위 없음·하한미달 {int((rk.fillna(0) <= 0).sum())})")
    p = d["participants"]
    exp_win = (1 / p[p > 0]).sum()
    print(f"참가업체 중앙 {p.median():.0f}곳 → 아무렇게나 넣었을 때 기대 1순위 {exp_win:.2f}건 (실제 1순위 "
          f"{int((d['결과분류'] == '1순위 구간').sum())}건)")
    # 추천 금액이 있었던 공고: 추천대로였으면?
    if "rec_amount" in d:
        a = d["a_value"].fillna(0)
        r = d["lower_rate"] / 100
        d["추천사정율"] = ((d["rec_amount"] - a) / r + a) / d["base_amt"] * 100
        rr = d[d["추천사정율"].notna() & has_w]
        if len(rr):
            win = ((rr["추천사정율"] >= rr["sajung_bid"]) & (rr["추천사정율"] < rr["winner_sajung"])).sum()
            low = (rr["추천사정율"] < rr["sajung_bid"]).sum()
            print(f"추천 금액이 있던 {len(rr)}건: 추천대로였으면 1순위 {win}건 · 하한미달 {low}건 · "
                  f"추천-실제 중앙 {(rr['추천사정율'] - rr['sajung_bid']).median():+.3f}%p · "
                  f"우리 실제 투찰-추천 중앙 {(rr['sajung'] - rr['추천사정율']).median():+.3f}%p")
    sc = analysis.pick_scorecard(df)
    if sc is not None and len(sc):
        cols = [c for c in sc.columns if "결과" in c]
        if cols:
            print("개찰 전 기록한 추천(성적표) 결과:", sc[cols[0]].value_counts().to_dict(), f"(총 {len(sc)}건)")


# ---------------- 7. 사정율 끝자리 ----------------
def digit_analysis(done: pd.DataFrame) -> None:
    section("7. 사정율 끝자리: 경쟁사가 딱 떨어지는 숫자(.x0)에 몰리나, 끝자리를 바꾸면 더 이기나")
    rk = analysis.load_ranks(done["bid_key"], light=True)
    rk = rk[rk["투찰사정율"].notna()]
    if rk.empty:
        print("개찰순위 자료 없음")
        return
    # 투찰사정율의 0.01%p 안 위치 (0.000 ~ 0.0099): 경쟁사가 소수 둘째 자리로 정해 넣으면 0 근처에 몰림
    frac = ((rk["투찰사정율"] * 100) % 1)
    near0 = ((frac < 0.1) | (frac > 0.9)).mean() * 100
    print(f"공고 {rk['bid_key'].nunique():,}건 · 상위권 투찰 {len(rk):,}개")
    print(f"소수 둘째 자리에 딱 맞춘 투찰(±0.001%p) 비율: {near0:.1f}% (아무렇게나면 20%)")
    h = np.histogram(frac, bins=10, range=(0, 1))[0]
    print("셋째 자리 분포(%): " + " ".join(f"{i}:{x / h.sum() * 100:.1f}" for i, x in enumerate(h)))
    # 끝자리 바꾸기 시험: 공고마다 실제 사정율 a, 1순위 사정율 w (상위권 투찰 중 a 이상 최소) →
    # 98~102% 를 0.01%p 간격으로 넣되 끝자리를 +0.000 ~ +0.009 로 바꿨을 때 [a, w) 안에 드는 공고 수
    act = done.set_index("bid_key")["sajung"]
    wins = np.zeros(10)
    n = 0
    for k, g in rk.groupby("bid_key"):
        a = act.get(k)
        if a is None or pd.isna(a):
            continue
        v = g["투찰사정율"].to_numpy()
        above = v[v >= a - 1e-9]
        if not len(above):
            continue
        w = above.min()
        n += 1
        for i in range(10):
            o = i / 1000
            lo_ = np.ceil((a - o) * 100 - 1e-9) / 100 + o      # a 이상인 첫 격자점
            wins[i] += 1 if lo_ < w - 1e-12 else 0
    print(f"\n끝자리별 '1순위가 됐을' 공고 수 (공고 {n:,}건, 0.01%p 간격 중 한 점이라도 낙찰구간에 든 경우)")
    print(" ".join(f"+0.00{i}:{int(x)}" for i, x in enumerate(wins)))
    if wins.sum():
        best = int(np.argmax(wins))
        print(f"가장 많이 이긴 끝자리 +0.00{best} ({int(wins[best])}건) · 끝자리 0 ({int(wins[0])}건) · "
              f"평균 {wins.mean():.1f}건 — 차이가 몇 건 수준이면 우연 범위")


# ---------------- 8. 왜 1순위가 안 되나 (연구) ----------------
def why_lose(df: pd.DataFrame, done: pd.DataFrame) -> None:
    section("8. 왜 1순위가 안 되나 — 연구 (비율·%p만)")
    region = db.company()["region"] or "울산"
    ind = analysis._context(df, analysis.company_keywords(), region)["ind"]
    ind = ind[ind["sajung"].between(97, 103) & ind["winner_sajung"].notna() & (ind["winner_sajung"] >= ind["sajung"])]
    ind = ind.sort_values("open_date")
    gap = ind["winner_sajung"] - ind["sajung"]
    print(f"[시장 전체: 같은 업종 개찰 {len(ind):,}건]")

    # (D) 실제 사정율이 어디에 떨어졌을 때 1등 폭이 넓은가 — '높은 빈자리 공략'의 근거 확인
    q = pd.qcut(ind["sajung"], 5, labels=["가장 낮음", "낮음", "가운데", "높음", "가장 높음"])
    t = pd.DataFrame({"실제 위치": q, "폭": gap, "참가": ind["participants"]}).groupby("실제 위치", observed=True).agg(
        공고=("폭", "size"), 실제범위=("폭", lambda x: ""), 폭중앙=("폭", "median"),
        폭평균=("폭", "mean"), 폭_0_05넘음=("폭", lambda x: (x > 0.05).mean() * 100), 참가중앙=("참가", "median"))
    rng = ind.groupby(q, observed=True)["sajung"].agg(["min", "max"])
    t["실제범위"] = [f"{a:.2f}~{b:.2f}" for a, b in rng.values]
    print("\n(1) 실제 사정율 위치별 1등 폭 (폭이 넓을수록 그 위치를 노린 사람이 이기기 쉬움)")
    print(t.round(4).to_string())

    # (A) 실제 사정율을 미리 알 수 있나 — 공고 전 정보로 나눈 그룹 중앙값 vs 전체 중앙값 (그 공고 이전 자료만)
    def col(c):
        return ind[c] if c in ind else None
    feats = {
        "예가범위(±2/±3)": (col("range_end").abs() + col("range_begin").abs()).round(1).astype(str)
        if col("range_end") is not None and col("range_begin") is not None else None,
        "금액대": pd.cut(ind["base_amt"], [0, 5e7, 1e8, 3e8, 1e9, 1e12], labels=False).astype(str),
        "지역제한 여부": (col("allowed_regions").fillna("") != "").astype(str) if col("allowed_regions") is not None else None,
        "계약방법": col("contract_method").fillna("").str[:4] if col("contract_method") is not None else None,
        "기관": col("org").fillna("") if col("org") is not None else None,
        "요일": ind["open_date"].dt.dayofweek.astype(str),
        "월": ind["open_date"].dt.month.astype(str),
    }
    print("\n(2) 실제 사정율을 공고 정보로 미리 맞힐 수 있나 (그 공고 이전 자료만, 오차가 작을수록 예측 가능)")
    vals = ind["sajung"].to_numpy()
    for name, f in feats.items():
        if f is None:
            continue
        hist_all, by_g, ea, eg = [], {}, [], []
        for v, g in zip(vals, f.to_numpy()):
            pg = by_g.get(g, [])
            if len(pg) >= 30 and len(hist_all) >= 300:
                ea.append(abs(v - np.median(hist_all[-500:])))
                eg.append(abs(v - np.median(pg[-200:])))
            by_g.setdefault(g, []).append(v)
            hist_all.append(v)
        if eg:
            print(f"  {name}: 시험 {len(eg):,}건 · 그룹 기준 오차 {np.median(eg):.3f}%p vs 전체 기준 {np.median(ea):.3f}%p "
                  f"(그룹이 더 가까운 경우 {np.mean(np.array(eg) < np.array(ea)) * 100:.0f}%)")

    # (B) 빈자리(경쟁사는 적게 넣는데 실제는 자주 나오는 구간)가 시간이 지나도 같은 곳인가
    rk = analysis.load_ranks(done["bid_key"], light=True)
    rk = rk[rk["투찰사정율"].notna()]
    if len(rk):
        bins = np.arange(98.6, 101.81, 0.2)
        mid = done["open_date"].median()
        rows = []
        for lab, dd in (("앞 절반", done[done["open_date"] < mid]), ("뒤 절반", done[done["open_date"] >= mid])):
            r2 = rk[rk["bid_key"].isin(dd["bid_key"])]
            a_h = np.histogram(ind[ind["open_date"].between(dd["open_date"].min(), dd["open_date"].max())]["sajung"], bins)[0]
            c_h = np.histogram(r2["투찰사정율"], bins)[0]
            ratio = (a_h / max(a_h.sum(), 1)) / np.maximum(c_h / max(c_h.sum(), 1), 1e-9)
            rows.append(ratio)
        out = pd.DataFrame({"구간": [f"{b:.1f}~{b + 0.2:.1f}" for b in bins[:-1]],
                            "앞 절반 실제/투찰": rows[0].round(2), "뒤 절반 실제/투찰": rows[1].round(2)})
        print("\n(3) 구간별 '실제가 나온 비율 ÷ 경쟁사가 넣은 비율' (1보다 크면 빈자리) — 앞·뒤 기간이 비슷하면 믿을 만함")
        print(out.to_string(index=False))
        ok = np.isfinite(rows[0]) & np.isfinite(rows[1]) & (rows[0] < 50) & (rows[1] < 50)
        if ok.sum() >= 5:
            print(f"  앞·뒤 기간 상관 {np.corrcoef(rows[0][ok], rows[1][ok])[0, 1]:.2f} (1에 가까울수록 빈자리가 꾸준함)")

    # (C) 개찰 전에 기록한 추천이 왜 졌나
    sc = analysis.pick_scorecard(df)
    if not sc.empty:
        sc = sc[sc["결과"] != "결과 대기"]
        d = sc["sajung_pick"] - sc["sajung"]
        print(f"\n(4) 개찰 전 기록한 추천 {len(sc)}건 채점: " + " · ".join(f"{k} {v}" for k, v in sc["결과"].value_counts().items()))
        if len(sc):
            print(f"  추천 − 실제 사정율 중앙 {d.median():+.3f}%p · 실제가 추천 ±0.1%p 안에 들어온 공고 {(d.abs() <= 0.1).mean() * 100:.0f}% · "
                  f"추천이 실제보다 0.5%p 넘게 높았던 공고 {(d > 0.5).mean() * 100:.0f}%")


# ---------------- 9. 국방 공고 ----------------
def d2b_analysis(df: pd.DataFrame) -> None:
    section("9. 국방(D2B) 공고: 1순위가 되는 폭과 이기는 방법")
    d = df[df["bid_key"].astype(str).str.startswith("D2B") & df["sajung"].notna() & df["winner_sajung"].notna()]
    d = d[(d["winner_sajung"] >= d["sajung"] - 0.01) & d["sajung"].between(97, 103)]
    n = df[~df["bid_key"].astype(str).str.startswith("D2B") & df["sajung"].notna() & df["winner_sajung"].notna()]
    n = n[(n["winner_sajung"] >= n["sajung"]) & n["sajung"].between(97, 103)]
    for lab, x in (("국방", d), ("나라장터(비교)", n)):
        g = (x["winner_sajung"] - x["sajung"])
        print(f"[{lab}] {len(x):,}건 · 참가 중앙 {x['participants'].median():.0f}곳 · 1순위 폭 중앙 {g.median():.4f}%p · "
              f"평균 {g.mean():.4f}%p · 폭 0.01%p 넘음 {(g > 0.01).mean() * 100:.1f}% · 실제 사정율 중앙 {x['sajung'].median():.3f} "
              f"(10~90% {x['sajung'].quantile(.1):.2f}~{x['sajung'].quantile(.9):.2f})")
    if len(d):
        # 아무 사정율이나 골랐을 때 1순위 확률 ≈ 1순위 폭 ÷ 실제 사정율이 퍼진 범위
        grid = np.round(np.arange(98.0, 102.01, 0.01), 2)
        a, b = d["sajung"].to_numpy(), d["winner_sajung"].to_numpy()
        wins = np.array([((a <= s_) & (s_ < b)).sum() for s_ in grid])
        best = grid[wins.argmax()]
        print(f"국방 과거 {len(d)}건에 사정율을 하나로 고정해 넣었다면: 가장 많이 이긴 {best:.2f}% → {wins.max()}건 "
              f"({wins.max() / len(d) * 100:.2f}%) · 평균 {wins.mean():.2f}건 · 무작위 기대(1/참가수 합) {(1 / d['participants']).sum():.2f}건")


def small_org_bids() -> pd.DataFrame:
    df = analysis.load_dataset()
    d = analysis.apply_filters(df[df["open_date"].notna()], keywords=analysis.company_keywords())
    r = analysis.limit_reasons(d)
    return d[r.str.contains("소수 참가", regex=False)]


def main(only: str = "") -> None:
    df = analysis.load_dataset()
    done = eligible_done(df)
    if done.empty:
        print("분석할 공고 없음")
        return
    if only.strip().lower() == "digits":
        digit_analysis(done)
        return
    if only.strip().lower() == "d2b":
        d2b_analysis(df)
        return
    if only.strip().lower() == "why":
        why_lose(df, done)
        return
    try:
        our_bids_analysis(df)
    except Exception as e:  # noqa: BLE001
        print("[our_bids_analysis 실패]", e)
    for f in (qualification_analysis, org_analysis, prelim_analysis, competitor_analysis, participant_analysis,
              digit_analysis):
        try:
            f(done)
        except Exception as e:  # noqa: BLE001
            print(f"[{f.__name__} 실패] {e}")


if __name__ == "__main__":
    import sys
    main(sys.argv[1] if len(sys.argv) > 1 else "")
