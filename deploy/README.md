# Deploying Cove

Cove listens on 127.0.0.1:8452 by default. Run it as a systemd user unit and publish it on a private network.

    cp deploy/cove.service ~/.config/systemd/user/ && systemctl --user daemon-reload && systemctl --user enable --now cove

Install-as-app and the camera barcode scanner need HTTPS. On Tailscale, `tailscale serve --bg --https=8452 http://127.0.0.1:8452` gives a tailnet-only HTTPS URL (never use `funnel`: Cove has no login of its own).

Identity comes from the `Tailscale-User-Login` / `Tailscale-User-Name` headers that `tailscale serve` adds. Cove trusts them only when the request arrives from loopback, so the server must stay bound to 127.0.0.1. Without those headers every caller is the shared "local" user.
