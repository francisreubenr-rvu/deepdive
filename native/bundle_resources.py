"""Package only enumerated source/assets. No home config, accounts, live run data or credentials."""
from pathlib import Path
import sys, shutil
src=Path(sys.argv[1]).resolve(strict=True)
dst=Path(sys.argv[2]).resolve(strict=True)
# Top-level runtime modules are supplied by project code. Extra files, examples and extensionless files are NOT swept up.
paths=['deepdive_engine.py','factcheck.py','director.py','director_discovery.py','director_verify.py','director_refresh.py','director_review.py','director_memory.py','director_benchmark.py','public/director.js',
       'intelligence.py','public/intelligence.js',
       'guesstimate.py','guesstimate_flow.py','gs_mapping.py','budgeting.py','playbooks.py','background.py','chart_workbook.py','calibration.py','benchmark_data/calibration-summary.json','public/guesstimate.js','public/guesstimate-print.js',
       'strategy.py','retrieval.py','snapshots.py','benchmarks.py','change_reports.py','fieldwork_slides.py',
       'public/roadmap.js','workbench.py','server.py','batches.py','monitoring.py','evidence.py','pipelines.py',
       'public/index.html','public/style.css','public/app.js','public/workspace.js',
       'skill/SKILL.md','skill/references/output-contract.md','skill/references/research-protocol.md','skill/scripts/validate_dossier.py']
# Optional named adapters when present; packaging fails at start for missing imports rather than continuing silently.
for p in ('providers.py','provider.py','opencode_provider.py','providers/__init__.py','providers/opencode.py','public/workbench.css','public/workbench.js','public/workbench.html'):
    if (src/p).is_file(): paths.append(p)
for name in paths:
    p=src/name
    if p.resolve(strict=True) != p or not p.is_file():
        raise SystemExit('Missing or linked bundle input: '+name)
    q=dst/name
    q.parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(p,q)
print(f'Packed {len(paths)} enumerated sources/assets (no runs, data stores or local credentials).')
