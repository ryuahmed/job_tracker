from pathlib import Path

DIRS = [
    "config",
    "data/job_pdfs",
    "data/db",
    "data/exports",
    "src/storage",
    "src/stage1_gmail",
    "src/stage2_pdfs",
    "src/stage3_gemini",
    "src/stage4_export",
]

FILES = [
    ".env",
    ".env.example",
    "requirements.txt",
    "run_tracker.bat",
    "config/__init__.py",
    "config/email_keywords.py",
    "config/ats_domains.py",
    "src/__init__.py",
    "src/config.py",
    "src/models.py",
    "src/orchestrator.py",
    "src/storage/__init__.py",
    "src/storage/sqlite_store.py",
    "src/stage1_gmail/__init__.py",
    "src/stage1_gmail/client.py",
    "src/stage1_gmail/parser.py",
    "src/stage1_gmail/fetcher.py",
    "src/stage2_pdfs/__init__.py",
    "src/stage2_pdfs/linker.py",
    "src/stage3_gemini/__init__.py",
    "src/stage3_gemini/tierer.py",
    "src/stage4_export/__init__.py",
    "src/stage4_export/exporter.py",
]

for d in DIRS:
    Path(d).mkdir(parents=True, exist_ok=True)

for f in FILES:
    Path(f).touch(exist_ok=True)

print("Project folders and files created successfully.")