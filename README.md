# Beszel Wallboard 1.2 — Docker edition

A small, legacy-browser-friendly dashboard for the Philips 10BDL3051T and similar displays. It reads Beszel Hub data through the PocketBase REST API and renders plain HTML/CSS/JavaScript (no frameworks, charts library, WebSockets, or external assets).

## What it shows

- Host: online/offline, CPU, memory, disk, load average (1/5/15), network, temperature, uptime, failed services.
- Containers: current container name, running/stopped/unhealthy state, CPU, memory, network rate, and Docker health when available.
- Auto-refresh every 15 seconds.

Container details are read from Beszel's `containers` collection. Beszel documents current container monitoring (CPU, memory, network, health and status) and exposes system-scoped collection read permissions to users with access to the parent system. The app does not connect directly to Docker and does not need the Docker socket.

## Deploy with Docker Compose (recommended)

### 1. Copy the project to your Ubuntu server

Extract this folder on the host. For example:

```bash
sudo mkdir -p /opt/beszel-wallboard
sudo cp -r beszel-wallboard/. /opt/beszel-wallboard/
cd /opt/beszel-wallboard
```

### 2. Configure Beszel access

```bash
cp .env.example .env
nano .env
chmod 600 .env
```

Set:

```ini
BESZEL_URL=http://host.docker.internal:8090
BESZEL_EMAIL=wallboard@example.local
BESZEL_PASSWORD=YOUR_READ_ONLY_USER_PASSWORD
```

The `host.docker.internal` alias is mapped to the Ubuntu host by Compose (`host-gateway`). This is appropriate when your Beszel Hub publishes its web/API port on the Ubuntu host, for example `8090:8090`.

If the Hub and wallboard are attached to the same user-defined Docker network, you can instead set `BESZEL_URL` to the Hub's Compose service name, for example `http://beszel:8090`, and attach the wallboard to that same network in `docker-compose.yml`. In that case you can remove the `extra_hosts` entry if desired.

Use a dedicated Beszel read-only account, and share the systems you want displayed with that account. The same account must be able to view the systems and their system-scoped container records.

### 3. Start it

```bash
docker compose up -d --build
```

Check status and logs:

```bash
docker compose ps
docker compose logs -f beszel-wallboard
```

Open from the Philips or another LAN device:

```text
http://UBUNTU_SERVER_IP:8088
```

For example `http://192.168.1.100:8088`.

### 4. Automatic startup and restart

The Compose service uses `restart: unless-stopped`, so Docker automatically restarts the wallboard after a crash and starts it again after host reboot, provided Docker itself is enabled at boot:

```bash
sudo systemctl enable --now docker
```

No Python installation or systemd unit for the wallboard is required on Ubuntu. The Python process runs inside the container. Docker Compose also defines a health check.

Useful commands:

```bash
docker compose restart beszel-wallboard
docker compose stop beszel-wallboard
docker compose start beszel-wallboard
docker compose down
```

## Updating

Keep your `.env` file. Replace the application files with the new release, then rebuild:

```bash
docker compose up -d --build
```

## Security notes

- The container runs as an unprivileged user, with a read-only root filesystem and no-new-privileges enabled.
- Do not mount `/var/run/docker.sock`. It is not needed: container metrics come from Beszel's API.
- `.env` contains the Beszel password. Keep it private and do not upload it to GitHub or share it.
- Port 8088 serves read-only monitoring information without a second login. Keep it on your trusted LAN and firewall it to the Philips display where practical. Do not expose it directly to the internet.

## Troubleshooting

- **Cannot reach Beszel**: from inside the container, `127.0.0.1` refers to the wallboard container, not the Ubuntu host. Use `http://host.docker.internal:8090` for a Hub port published on the host, or use the Hub's service name on a shared Docker network.
- **No systems visible**: share the systems with the dedicated read-only Beszel user.
- **No containers shown but host metrics work**: check that the host's Beszel Agent has Docker/Podman integration configured and can read the Docker socket. Also verify the read-only user can read the system's container records. Beszel's `containers` collection is queried per system.
- **Container collection access error**: make sure the Hub user has access to that system. If the Hub version/role does not permit reading the `containers` collection, host metrics still display and the container panel will report unavailable.
- **Temperature missing**: the Beszel Agent must be able to read a hardware sensor; VMs and some containerised agents may not expose sensors.

## Configuration

| Variable | Default | Description |
|---|---|---|
| `BESZEL_URL` | `http://host.docker.internal:8090` | Hub address as seen from the wallboard container |
| `BESZEL_EMAIL` | empty | Dedicated read-only user email |
| `BESZEL_PASSWORD` | empty | Dedicated read-only user password |
| `WALLBOARD_HOST` | `0.0.0.0` | Web server bind address inside container |
| `WALLBOARD_PORT` | `8088` | Web server port inside container |
| `BESZEL_TIMEOUT` | `8` | Seconds allowed for each Hub API request |
