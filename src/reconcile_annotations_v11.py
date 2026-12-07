"""Reconcile the two blind namespaces without opening mappings or outcomes."""
import csv
import re
import unicodedata
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "data/processed/v2/samples"
OUT = SAMPLES.parent / "annotations"
MEMBER = ROOT.parent / "其他小组成员标注数据"


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def firm(name):
    return re.sub(r"(?:股份有限公司|有限责任公司|有限公司)$", "", unicodedata.normalize("NFKC", name).strip())


def fingerprints(text):
    # Unique 20-Han-character sequences. Offsets are independent of paragraph numbers.
    text = re.sub(r"[^一-鿿]", "", text)
    return {text[i:i+20] for i in range(len(text)-19)}


def main():
    ext = rows(next(MEMBER.glob("01_*.csv")))
    reservation = rows(SAMPLES / "B_reservation.csv")
    by_date = defaultdict(list)
    for e in ext:
        by_date[e["股票代码"].zfill(6), e["资料发布日期"]].append(e)
    archive = next(MEMBER.glob("盲标*.zip"))
    index = defaultdict(list)
    with zipfile.ZipFile(archive) as z:
        for n in z.namelist():
            if re.search(r"/texts/B\d{3}\.txt$", n):
                for fp in fingerprints(z.read(n).decode("utf-8-sig")):
                    index[fp].append(Path(n).stem)
    assert len(ext) == 102 and len(reservation) == 120
    reserved = {r["blind_id"]:r for r in reservation}
    output = []
    for group, count in [("A",30),("B",120)]:
        paths = sorted((SAMPLES / f"{group}_blind").glob("*.txt"))
        assert len(paths) == count
        for path in paths:
            bid = path.stem
            overlap = Counter()
            for fp in fingerprints(path.read_text(encoding="utf-8-sig")):
                candidates = index.get(fp, [])
                if len(candidates) == 1:
                    overlap[candidates[0]] += 1
            nearest, hits = overlap.most_common(1)[0] if overlap else ("",0)
            same = []
            exact = []
            if group == "B":
                r = reserved[bid]
                same = by_date[r["stock_code"].zfill(6),r["publish_date"]]
                exact = [e for e in same if firm(e["机构"]) == firm(r["institution"])]
            assert len(exact) <= 1
            output.append([group,bid,"reuse" if exact else "new",exact[0]["report_id"] if exact else "",
                           ",".join(e["report_id"] for e in same),nearest,hits])
    OUT.mkdir(parents=True,exist_ok=True)
    with (OUT/"dedup_worklist_v1.1.csv").open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f)
        w.writerow(["sample_set","local_id","action","member_id","same_stock_date","closest_member_text","unique_20char_matches"])
        w.writerows(output)
    for r in output:
        if r[4]: print(r)
    print("A strongest text matches",sorted(output[:30],key=lambda r:-r[-1])[:5])


if __name__ == "__main__":
    main()
