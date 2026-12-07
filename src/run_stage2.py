"""One-command entry point. Run from anywhere; all data paths are project-relative.

.venv/bin/python src/run_stage2.py --stage 2a
.venv/bin/python src/run_stage2.py --stage 2b
"""
from __future__ import annotations
import argparse
import subprocess
import sys
from pipeline_v2 import PROJECT_DIR

def run(name,*args):
    print('RUN '+name,flush=True)
    subprocess.run([sys.executable,str(PROJECT_DIR/'src'/name),*args],cwd=PROJECT_DIR,check=True)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--stage',choices=['2a','2b'],required=True)
    p.add_argument('--join-c-outcomes',action='store_true');args=p.parse_args()
    try:
        if args.join_c_outcomes:
            if args.stage!='2b':p.error('--join-c-outcomes requires --stage 2b')
            from freeze_scoring import join_outcomes
            join_outcomes()
            return
        if args.stage=='2a':
            for name in ('backfill_ftshare.py','parse_reports_v2.py','build_panel.py','prepare_samples_v2.py'):run(name)
            run('ingest_csmar.py','--check-only');run('make_step2_report.py')
        else:
            run('build_samples_abc.py',*(['--join-c-outcomes'] if args.join_c_outcomes else []));run('make_step2_report.py')
    except subprocess.CalledProcessError as e:raise SystemExit(e.returncode)

if __name__=='__main__':main()
