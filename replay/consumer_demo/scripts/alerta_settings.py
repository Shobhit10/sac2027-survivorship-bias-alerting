# Alerta 9.1.0 server settings for the RQ4 consumer demo.
# Everything not set here is Alerta's shipped default (alerta/settings.py), in particular:
#   PLUGINS = ['remote_ip', 'reject', 'heartbeat', 'blackout', 'forwarder'], DEFAULT_ENVIRONMENT = 'Production',
#   ALERT_TIMEOUT = 86400, the default 'Alerta' alarm model (alerta/models/alarms/alerta.py).
import os

DATABASE_URL = 'postgres://alerta@127.0.0.1:19123/alerta'
DATABASE_NAME = 'alerta'
AUTH_REQUIRED = False            # local demo only; no API key needed for the Alertmanager webhook
SECRET_KEY = 'rq4-consumer-demo-local-only-not-a-secret'
LOG_LEVEL = 'INFO'               # logs every state transition ("State Transition: Rule #...")
# Windows-only workaround (configuration, not code): without 'file' in LOG_HANDLERS Alerta points its
# RotatingFileHandler at '/dev/null', which does not exist on Windows. Log to a real file instead.
LOG_HANDLERS = ['file']
LOG_FILE = os.environ.get('ALERTA_DEMO_LOG_FILE', 'alertad.log')
