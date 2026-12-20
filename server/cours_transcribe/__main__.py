import logging

from .config import Settings
from .engine import RoutingEngine
from .http_server import create_server
from .jobs import JobManager


def main():
    logging.basicConfig(level=logging.INFO)
    settings = Settings.from_env()
    jobs = JobManager(RoutingEngine(settings.threads), settings.output_dir, settings.keep_audio)
    server = create_server(jobs, settings)
    logging.info("Écoute sur http://%s:%d (sortie : %s)", settings.host, settings.port, settings.output_dir)
    server.serve_forever()


if __name__ == "__main__":
    main()
