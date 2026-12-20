import logging

from .config import Settings
from .engine import WhisperCppEngine, vulkan_built
from .http_server import create_server
from .jobs import JobManager
from .orca_send import RecipientStore
from .streaming import StreamManager


def main():
    logging.basicConfig(level=logging.INFO)
    settings = Settings.from_env()
    engine = WhisperCppEngine(
        settings.whisper_cpp_model, settings.threads, settings.idle_unload_seconds
    )
    jobs = JobManager(engine, settings.output_dir, settings.keep_audio)
    streams = StreamManager(engine, settings.output_dir, settings.keep_audio)
    recipients = RecipientStore(settings.recipients_path)
    server = create_server(jobs, settings, streams, engine, recipient_store=recipients)
    logging.info(
        "Écoute sur http://%s:%d (modèle : %s, Vulkan compilé : %s, sortie : %s)",
        settings.host, settings.port, settings.whisper_cpp_model, vulkan_built(), settings.output_dir,
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
