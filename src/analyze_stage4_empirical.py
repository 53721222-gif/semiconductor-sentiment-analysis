"""Offline, event-level C analysis after verified scoring freeze and outcome join."""
import argparse
import json

import numpy as np
import pandas as pd
from scipy import stats
import statsmodels.api as sm

from freeze_scoring import LOCK, PANEL, RECEIPT, verified_lock
from pipeline_v2 import PROJECT_DIR, CUTOFF, sha256
from stage3_io import atomic_file

ROOT = PROJECT_DIR/"results/v2/v1.1.1"
TABLES = ROOT/"empirical"
ALPHAS = ["alpha_5","alpha_20","alpha_60"]
EARN = ["surprise_pct","miss","miss10","miss_size"]
BANDS = ["zero","weak_negative","low","medium","high"]


def yes(x):
    return x.astype(str).str.lower().isin(["true","1","1.0"])


def prepare(p, base):
    p = p.copy()
    for group, col in [("b0_rating","b0"),("b1_dictionary","b1")]:
        b = base.loc[base.group.eq(group),["report_id","input_hash","score","status"]].copy()
        if set(b.report_id)!=set(p.report_id):
            raise ValueError("Baseline universe mismatch")
        b[col] = b.score.where(b.status.eq("ok"))
        p = p.merge(b[["report_id","input_hash",col]],on=["report_id","input_hash"],validate="one_to_one",how="left",indicator=True)
        if not p.pop("_merge").eq("both").all():
            raise ValueError("Baseline input hashes differ")
    p["year"] = pd.to_datetime(p.available_date,errors="raise").dt.year
    p["maintained"] = yes(p.maintained_positive)&p.rating.isin(["买入","增持"])
    p["divergence"] = p.warning.where(p.maintained)
    # Pre-report matching only. The stricter earnings universe is defined separately.
    p["single_forecast"] = (p.forecast_match_method.isin(["shared_report_id","unique_issuer_report_date_institution"])
                            &p.forecast_value.notna() & p.forecast_date.le(p.available_date))
    valid = (p.earnings_status.eq("ok") & p.single_forecast & yes(p.first_release_confirmed)
             & p.actual_first_disclosure_date.gt(p.available_date) & p.period_end.notna())
    p["surprise_pct"] = p.surprise_pct.where(valid)
    p["miss"] = p.surprise_pct.lt(0).astype(float).where(p.surprise_pct.notna())
    p["miss10"] = p.surprise_pct.le(-.1).astype(float).where(p.surprise_pct.notna())
    p["miss_size"] = -p.surprise_pct.where(p.miss.eq(1))
    for y in ALPHAS:
        h=y.split("_")[1]
        start=p[f"ind_ret_{h}_start_date"]
        end=p[f"t{h}_date"]
        if (p[y].notna() & ~(start.notna() & end.notna() & start.gt(p.available_date) & end.gt(start)).fillna(False)).any():
            raise ValueError("Alpha timing violation: "+y)
    p["band"] = pd.Series(pd.NA,index=p.index,dtype="string")
    p.loc[p.HCS.eq(0),"band"]="zero"
    p.loc[p.warning.eq(0)&p.HCS.gt(0),"band"]="weak_negative"
    pos=p.warning.eq(1)
    p.loc[pos,"band"]=pd.cut(p.loc[pos,"HCS"],[-1,20,35,100],labels=BANDS[2:]).astype(str)
    return p


def samples(panel):
    dev=panel.loc[panel.available_date.lt(CUTOFF)].copy()
    for y in ALPHAS:
        dev[y]=dev[y].where(dev["t"+y.split("_")[1]+"_date"].lt(CUTOFF))
    dev[EARN]=dev[EARN].where(dev.actual_first_disclosure_date.lt(CUTOFF),axis=0)
    strict=(panel.available_date.ge(CUTOFF)&yes(panel.strict_oos_eligible)&panel.role.eq("C_prediction"))
    return {"all":panel,"development":dev,"strict_oos":panel.loc[strict]}


def compare(x,y):
    a,b=x.dropna(),y.dropna()
    result=dict(n1=len(a),n0=len(b),mean1=a.mean(),mean0=b.mean(),diff=a.mean()-b.mean(),
                median1=a.median(),median0=b.median())
    for name in ("pooled_t","welch_t","mw_u"):
        result[name]=result[name+"_p"]=np.nan
    if len(a) and len(b):
        result["mw_u"],result["mw_u_p"]=stats.mannwhitneyu(a,b,alternative="two-sided",method="asymptotic")
    if min(len(a),len(b))>=2 and (a.var()>0 or b.var()>0):
        for name,equal in [("pooled_t",True),("welch_t",False)]:
            result[name],result[name+"_p"]=stats.ttest_ind(a,b,equal_var=equal)
    return result


def mean_ci(g,y):
    v=g[["stock_code",y]].dropna()
    n=len(v); m=v[y].mean(); k=v.stock_code.nunique()
    ci=np.nan
    if k>1:
        sums=(v[y]-m).groupby(v.stock_code).sum()
        se=np.sqrt(k/(k-1)*sums.pow(2).sum())/n
        ci=stats.t.ppf(.975,k-1)*se
    return dict(n=n,stocks=k,mean=m,ci95=ci)


def regress(g,y,terms,model):
    cols=[y,"stock_code","year","sw_l3",*terms]
    d=g[cols].dropna()
    result=dict(model=model,outcome=y,n=len(d),stocks=d.stock_code.nunique())
    if d.empty:
        return [dict(result,status="empty")]
    fixed=pd.get_dummies(d[["year","sw_l3"]].astype(str),drop_first=True,dtype=float)
    design=sm.add_constant(fixed,has_constant="add")
    accepted=[]; omitted=[]
    for term in terms:
        candidate=design.assign(**{term:d[term].astype(float)})
        if np.linalg.matrix_rank(candidate)>np.linalg.matrix_rank(design):
            design=candidate
            accepted.append(term)
        else:
            omitted.append(term)
    result["omitted"]=",".join(omitted)
    if len(d)<=len(design.columns) or result["stocks"]<2:
        return [dict(result,status="insufficient_variation")]
    fit=sm.OLS(d[y].astype(float),design).fit(cov_type="cluster",cov_kwds={"groups":d.stock_code},use_t=True)
    if not accepted:
        return [dict(result,status="controls_only",r2=fit.rsquared)]
    return [dict(result,status="ok",term=t,beta=fit.params[t],se=fit.bse[t],p=fit.pvalues[t],r2=fit.rsquared) for t in accepted]


def analyze(panel):
    rows={k:[] for k in ["coverage","group_tests","means","regressions","correlations","quintiles"]}
    # Calibration uses only pre-cutoff scores; keep ties together.
    train=panel.loc[panel.available_date.lt(CUTOFF)&panel.prediction_status.eq("ok"),"HCS"]
    cuts=np.unique(train.quantile([.2,.4,.6,.8]).dropna())
    for sample,all_rows in samples(panel).items():
        g=all_rows[all_rows.prediction_status.eq("ok")]
        rows["coverage"].append(dict(sample=sample,total=len(all_rows),ok=len(g),**{y:int(g[y].count()) for y in ALPHAS+EARN}))
        def tests(frame,family,level,ys):
            for y in ys:
                rows["group_tests"].append(dict(sample=sample,family=family,level=level,outcome=y,
                    **compare(frame.loc[frame.warning.eq(1),y],frame.loc[frame.warning.eq(0),y])))
        tests(g,"warning","all",ALPHAS+EARN)
        maintained=g[g.maintained]
        tests(maintained,"divergence","maintained_positive",ALPHAS+EARN)
        tests(g[g.single_forecast],"single_forecast","matched",ALPHAS+EARN)
        for column in ["year","sw_l3"]:
            for level,sub in g.groupby(column,dropna=False):
                tests(sub,column,str(level),ALPHAS+EARN)
        for y in ALPHAS+EARN:
            for col,levels in [("warning",[0,1]),("band",BANDS)]:
                for level in levels:
                    rows["means"].append(dict(sample=sample,group=col,level=level,outcome=y,**mean_ci(g[g[col].eq(level)],y)))
            # Long zero-HCS, short high-warning; this is an event mean spread.
            rows["group_tests"].append(dict(sample=sample,family="zero_minus_high",level="zero-high",outcome=y,
                **compare(g.loc[g.band.eq("zero"),y],g.loc[g.band.eq("high"),y])))
            for r in regress(g,y,["warning"],"warning_fe"):
                rows["regressions"].append(dict(sample=sample,**r))
            if y not in ALPHAS:
                continue
            for scope,sub in [("all",g),("maintained",maintained)]:
                common=sub.dropna(subset=["b0","b1","warning"])
                for name,terms in [("baselines",["b0","b1"]),("incremental",["b0","b1","warning"])]:
                    for r in regress(common,y,terms,scope+"_"+name):
                        rows["regressions"].append(dict(sample=sample,**r))
            for signal in ["HCS","warning","divergence","b0","b1"]:
                d=g[[signal,y]].dropna()
                rho,pv=(stats.spearmanr(d[signal],d[y]) if min(d.nunique())>1 else (np.nan,np.nan))
                rows["correlations"].append(dict(sample=sample,signal=signal,outcome=y,n=len(d),rho=rho,p=pv))
            if len(train):
                bins=pd.cut(g.HCS,[-np.inf,*cuts,np.inf],include_lowest=True)
                for interval,sub in g.groupby(bins,observed=False):
                    rows["quintiles"].append(dict(sample=sample,interval=str(interval),outcome=y,**mean_ci(sub,y)))
    tables={k:pd.DataFrame(v) for k,v in rows.items()}
    increments=[]
    regressions=tables["regressions"]
    for (sample,y),fits in regressions.groupby(["sample","outcome"]):
        if y not in ALPHAS:
            continue
        for scope in ["all","maintained"]:
            before=fits[fits.model.eq(scope+"_baselines")].iloc[0]
            after=fits[fits.model.eq(scope+"_incremental")]
            warn=after.loc[after.get("term",pd.Series(index=after.index,dtype=str)).eq("warning")]
            r=warn.iloc[0] if len(warn) else {}
            increments.append(dict(sample=sample,outcome=y,scope=scope,n=before.n,
                baseline_r2=before.get("r2",np.nan),full_r2=r.get("r2",np.nan),
                delta_r2=r.get("r2",np.nan)-before.get("r2",np.nan),
                warning_beta=r.get("beta",np.nan),cluster_p=r.get("p",np.nan)))
    tables["incremental"]=pd.DataFrame(increments)
    monotone=[]
    bands=tables["means"].query("group=='band'")
    for (sample,y),g in bands.groupby(["sample","outcome"]):
        vals=g.set_index("level")["mean"].reindex(["zero","low","medium","high"])
        sign=-1 if y in ALPHAS+["surprise_pct"] else 1
        direction=(bool((sign*vals.diff().dropna()>=0).all()) if vals.notna().all() else None)
        monotone.append(dict(sample=sample,outcome=y,expected_order=direction,
                             **{k:vals[k] for k in vals.index}))
    tables["monotonicity"]=pd.DataFrame(monotone)
    return tables


def costs(p,price_in,price_out):
    def one(g,group):
        prompt=g.prompt_tokens.sum(min_count=1); completion=g.completion_tokens.sum(min_count=1)
        cost=np.nan
        if price_in is not None and price_out is not None and g[["prompt_tokens","completion_tokens"]].notna().all().all():
            cost=(prompt*price_in+completion*price_out)/1e6
        return dict(group=group,n=len(g),attempts=g.attempts.sum(),elapsed_sum_s=g.elapsed_s.sum(),mean_s=g.elapsed_s.mean(),
                    prompt_tokens=prompt,completion_tokens=completion,total_tokens_est=g.total_tokens_est.sum(min_count=1),
                    prompt_price_per_m=price_in,completion_price_per_m=price_out,estimated_cost=cost)
    return pd.DataFrame([one(p,"all"),*[one(g,str(k)) for k,g in p.groupby("prediction_status")]])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline",action="store_true",help="Use local frozen files only (default)")
    parser.add_argument("--input-price",type=float,help="Effective price per million input tokens")
    parser.add_argument("--output-price",type=float,help="Same currency per million output tokens")
    parser.add_argument("--figures",action="store_true",help="Also regenerate all four figures")
    a=parser.parse_args()
    if (a.input_price is None)!=(a.output_price is None) or any(x is not None and x<0 for x in [a.input_price,a.output_price]):
        parser.error("Supply both nonnegative token prices or neither")
    verified_lock()
    receipt=json.loads(RECEIPT.read_text())
    if receipt!={"panel_sha256":sha256(PANEL),"lock_sha256":sha256(LOCK)}:
        raise ValueError("Joined panel does not match current C lock")
    p=prepare(pd.read_csv(PANEL,dtype={"stock_code":str,"sw_l3":str}),pd.read_csv(ROOT/"baselines/C.csv"))
    write_results(p,a.input_price,a.output_price,a.figures)


def write_results(p,input_price=None,output_price=None,figures=False):
    result=analyze(p)
    result["costs"]=costs(p,input_price,output_price)
    for name,df in result.items():
        with atomic_file(TABLES/(name+".csv"),"utf-8-sig") as f:
            df.to_csv(f,index=False)
    summary=["# C 组冻结后实证结果","", "收益、概率与业绩偏差以小数存储。下表的差为阳性均值减阴性均值。","",
             "| 样本 | 有效预测 / 全体 | 指标 | 阳性 n | 阴性 n | 均值差 | Welch p |","|---|---:|---|---:|---:|---:|---:|"]
    for row in result["coverage"].itertuples():
        tests=result["group_tests"].query("family=='warning' and sample==@row.sample")
        for r in tests.itertuples():
            summary.append(f"| {row.sample} | {row.ok}/{row.total} | {r.outcome} | {r.n1} | {r.n0} | {r.diff:.4g} | {r.welch_t_p:.3g} |")
    summary += ["","开发期各指标仅采用截止 2024-07-01 前已兑现的结果。严格样本外同时要求 strict_oos_eligible 和 C_prediction，剔除 A/B 与历史开发暴露。全样本包含这些报告。",
                "HCS 0 与弱阴性（非零但五维均低于 3）单列；阳性分档预设为 ≤20、25–35、≥40。分位表采用开发期五分位切点，同分并组；zero_minus_high 是事件收益均值差，未扣成本。",
                "盈利偏差限同篇可匹配预测、相同报告期且已核实的首次归母实际值。miss_size 是已落空样本的平均下行幅度。single_forecast 是有同篇预测的研报子样本；业绩检验与全样本可具有相同分母。",
                "均值误差棒与固定效应回归按股票聚类。普通双样本检验与秩相关 p 值未调整事件重叠及多重检验。增量回归使用相同完整观测，比较加入预警前后的 R² 及预警系数。分年度、行业检验见 group_tests.csv。",
                "耗时为含重试的累计 HTTP 秒数。成本按传入的每百万 token 有效单价估算，缺价留空。"]
    def section(title,frame,cols):
        summary.extend(["","## "+title,"","| "+" | ".join(cols)+" |","|"+"---|"*len(cols)])
        for values in frame[cols].itertuples(index=False,name=None):
            def fmt(v):
                if pd.isna(v):return "—"
                return f"{v:.4g}" if isinstance(v,(float,np.floating)) else str(v)
            summary.append("| "+" | ".join(map(fmt,values))+" |")
    section("严格样本外分档均值与顺序",result["monotonicity"].query("sample=='strict_oos'"),
            ["outcome","zero","low","medium","high","expected_order"])
    section("严格样本外增量回归",result["incremental"].query("sample=='strict_oos'"),
            ["scope","outcome","n","warning_beta","cluster_p","delta_r2"])
    selected=result["group_tests"].query("sample=='all' and outcome=='alpha_20' and family in ['divergence','year','sw_l3','single_forecast','zero_minus_high']")
    section("全样本 20 日收益差与稳健性",selected,["family","level","n1","n0","diff","pooled_t_p","welch_t_p","mw_u_p"])
    section("评分资源消耗",result["costs"],["group","n","attempts","mean_s","elapsed_sum_s","total_tokens_est","estimated_cost"])
    with atomic_file(TABLES/"summary.md") as f:
        f.write("\n".join(summary).replace('nan','—')+"\n")
    if figures:
        from make_paper_figures import generate
        generate()
    print(TABLES)


if __name__=="__main__":
    main()
