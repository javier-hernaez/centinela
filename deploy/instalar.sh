#!/bin/sh
# Instala Centinela como servicio systemd de usuario: arranca solo y se
# reinicia si se cae. Se puede volver a ejecutar para actualizar la unidad.
set -eu

repo=$(cd "$(dirname "$0")/.." && pwd)
python=$(command -v python3 || true)
if [ -z "$python" ] || ! "$python" -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
    echo "Hace falta Python 3.11 o posterior (python3)." >&2
    exit 1
fi

unidad="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/centinela.service"
mkdir -p "$(dirname "$unidad")"
cat > "$unidad" <<EOF
[Unit]
Description=Centinela: vigilancia de apps y servicios
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$repo
ExecStart=$python -m centinela servir
Restart=always
RestartSec=5
Environment=PYTHONUNBUFFERED=1
NoNewPrivileges=yes
UMask=0077
LockPersonality=yes
RestrictRealtime=yes
RestrictSUIDSGID=yes

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable centinela.service >/dev/null
systemctl --user restart centinela.service

echo "Centinela instalado y en marcha."
(cd "$repo" && "$python" -m centinela rutas)
echo "Panel:   http://127.0.0.1:8020/   (registro: journalctl --user -u centinela -f)"
if ! loginctl show-user "$(id -un)" -p Linger 2>/dev/null | grep -q '=yes'; then
    echo "Para que arranque sin iniciar sesión: sudo loginctl enable-linger $(id -un)"
fi
