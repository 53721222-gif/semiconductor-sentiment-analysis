"""Render local Stage 4 tables as 300 DPI paper figures. --only-b works before C finishes."""
import argparse

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.ticker import PercentFormatter
import numpy as np
import pandas as pd

from pipeline_v2 import PROJECT_DIR

ROOT=PROJECT_DIR/"results/v2/v1.1.1"
DEST=ROOT/"figures"
TABLES=ROOT/"empirical"
BLUE,RED,GREEN="#336989","#AC5339","#39816E"
SAMPLES=[("all","全样本"),("strict_oos","严格样本外")]


def setup():
    installed={f.name for f in font_manager.fontManager.ttflist}
    fonts=["PingFang SC","Heiti SC","Arial Unicode MS","Noto Sans CJK SC","WenQuanYi Zen Hei","STHeiti"]
    matplotlib.rcParams.update({"font.family":[*[f for f in fonts if f in installed],"DejaVu Sans"],
                              "axes.spines.top":False,"axes.spines.right":False,"axes.unicode_minus":False,
                              "font.size":10,"savefig.dpi":300})
    DEST.mkdir(parents=True,exist_ok=True)


def save(fig,name):
    fig.savefig(DEST/name,dpi=300,bbox_inches="tight",facecolor="white")
    plt.close(fig)


def pct(ax):
    ax.yaxis.set_major_formatter(PercentFormatter(1,decimals=1))
    ax.axhline(0,color="#999999",lw=.6)
    ax.grid(axis="y",lw=.4,alpha=.35)
    ax.set_axisbelow(True)


def fig_b():
    data=pd.read_csv(ROOT/"evaluation/B/all/metrics.csv")
    keys=["b0_rating","b1_dictionary","b2_zero_shot","ablation_no_section","ablation_no_antinoisy","ablation_no_evidence","full"]
    labels=["正式评级","负面词典","零样本","去章节","去语义抗噪","去证据","完整组"]
    cols=["f1","precision","recall","first_schema_rate"]
    fig,axes=plt.subplots(1,2,figsize=(10.4,4.2),layout="constrained")
    for ax,(w,title) in zip(axes,[("unit","未加权"),("design_weight","设计权重 IPW")]):
        a=data[data.weight.eq(w)].set_index("group").loc[keys]
        grid=a[cols].to_numpy()
        ax.imshow(grid,vmin=0,vmax=1,cmap="Blues",aspect="auto")
        for i,j in np.ndindex(grid.shape):
            v=grid[i,j]
            ax.text(j,i,"—" if np.isnan(v) else f"{v:.3f}",ha="center",va="center",color="white" if v>.58 else "#243746")
        ax.set_xticks(range(4),["F1","精确率","召回率","首次 Schema"])
        ax.set_yticks(range(7),[f"{label}  {n}/120" for label,n in zip(labels,a.n_ok)])
        ax.set_title(title)
    fig.suptitle("B 组正式盲测    有效预测数与识别表现")
    save(fig,"01_B_text_evaluation.png")


def fig_alpha(means):
    fig,axes=plt.subplots(1,2,figsize=(9,3.8),sharey=True,layout="constrained")
    for ax,(key,title) in zip(axes,SAMPLES):
        x=np.arange(3)
        for i,(lv,color,label) in enumerate([("0",BLUE,"阴性"),("1",RED,"阳性")]):
            d=means[(means["sample"]==key)&(means.group=="warning")&(means.level==lv)].set_index("outcome").reindex(["alpha_5","alpha_20","alpha_60"])
            ax.bar(x+(i-.5)*.35,d["mean"],.34,yerr=d.ci95,color=color,label=label,capsize=3)
        ax.set_xticks(x,["5 日","20 日","60 日"]);ax.set_title(title);pct(ax)
    axes[0].set_ylabel("累计行业调整超额收益");axes[1].legend(frameon=False)
    fig.suptitle("各持有期平均 Alpha 与按股票聚类的 95% 区间")
    save(fig,"02_C_event_alpha.png")


def fig_bands(means):
    fig,axes=plt.subplots(2,2,figsize=(10,6.6),layout="constrained",sharex=True)
    levels=["zero","weak_negative","low","medium","high"]
    for j,(key,title) in enumerate(SAMPLES):
        for i,ys in enumerate([["alpha_20","alpha_60"],["miss","miss10"]]):
            ax=axes[i,j]
            for y,color,label in zip(ys,[BLUE,RED],["20 日","60 日"] if i==0 else ["低于预测","低于预测至少 10%"]):
                d=means[(means["sample"]==key)&(means.group=="band")&(means.outcome==y)].set_index("level").reindex(levels)
                ax.plot(range(5),d["mean"],marker="o",color=color,label=label)
            ax.set_xticks(range(5),["0 分","弱阴性","阳性低","阳性中","阳性高"]);pct(ax)
            if i==0:ax.set_title(title)
            if j==0:ax.set_ylabel(["行业调整 Alpha","财报落空率"][i])
            ax.legend(frameon=False,fontsize=8)
    fig.suptitle("HCS 分档与后续收益、财报兑现")
    save(fig,"03_C_HCS_outcomes.png")


def fig_year(tests):
    fig,ax=plt.subplots(figsize=(7.8,3.8),layout="constrained")
    for k,(y,color) in enumerate(zip(["alpha_5","alpha_20","alpha_60"],[GREEN,BLUE,RED])):
        d=tests[(tests["sample"]=="all")&(tests.family=="year")&(tests.outcome==y)].set_index("level").reindex(["2023","2024","2025"])
        ax.bar(np.arange(3)+(k-1)*.24,d["diff"],.23,label=y[6:]+" 日",color=color)
    ax.set_xticks(range(3),["2023","2024","2025"]);ax.set_ylabel("阳性减阴性的平均 Alpha 差");pct(ax)
    ax.set_title("分年度比较    依研报可用日归属年份");ax.legend(frameon=False,ncols=3)
    save(fig,"04_C_year_robustness.png")


def generate(only_b=False):
    setup()
    fig_b()
    if not only_b:
        means=pd.read_csv(TABLES/"means.csv",dtype={"level":str})
        fig_alpha(means);fig_bands(means)
        fig_year(pd.read_csv(TABLES/"group_tests.csv",dtype={"level":str}))
    print(DEST)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--only-b",action="store_true")
    p.add_argument("--offline",action="store_true",help="Render exclusively from saved CSVs (default)")
    generate(p.parse_args().only_b)
