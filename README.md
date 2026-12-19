# Telegram Instance Factory

Orchestrator ("mother bot") that provisions, tracks and tunnels isolated bot instances on demand.

## Features
- Instance registry and lifecycle management
- Tunnel provisioning per instance
- Submission handling

## Tech stack
Python, systemd, cloudflared

## Setup
```bash
pip install -r requirements.txt   # if present
cp .env.example .env              # then fill in your own values
```

> All credentials, user data and session files are intentionally excluded. Configure everything through environment variables.
