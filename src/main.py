from src.config import Settings
from src.orchestrator import JobTrackerOrchestrator

if __name__ == "__main__":
    JobTrackerOrchestrator(Settings()).run()