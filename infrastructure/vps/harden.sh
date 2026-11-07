#!/usr/bin/env bash
# Host hardening and tuning (Ubuntu 24.04, as root). Safe to run again.
set -euo pipefail

# SSH: keys only. Needs a working key in authorized_keys; hPanel's browser terminal stays available as a way in.
test -s /root/.ssh/authorized_keys
cat > /etc/ssh/sshd_config.d/10-rasd.conf <<'CONF'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin prohibit-password
MaxAuthTries 3
LoginGraceTime 30
X11Forwarding no
AllowAgentForwarding no
AllowTcpForwarding no
ClientAliveInterval 300
ClientAliveCountMax 2
LogLevel VERBOSE
CONF
sshd -t
systemctl reload ssh

apt-get update -qq
apt-get install -y -qq fail2ban unattended-upgrades
cat > /etc/fail2ban/jail.d/sshd.local <<'CONF'
[sshd]
enabled = true
backend = systemd
maxretry = 4
findtime = 10m
bantime = 1h
bantime.increment = true
bantime.maxtime = 1w
CONF
systemctl enable --now fail2ban
systemctl restart fail2ban

# Security updates install by themselves. A kernel update reboots at night; services come back on their own and
# recover_stalled_runs resumes a campaign that was running.
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'CONF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT::Periodic::AutocleanInterval "7";
CONF
cat > /etc/apt/apt.conf.d/52rasd-reboot <<'CONF'
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "02:30";
Unattended-Upgrade::Remove-Unused-Kernel-Packages "true";
CONF

ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp
ufw allow 80/tcp
ufw allow 443/tcp
ufw allow 443/udp
ufw --force enable

# Swap only as a safety net: a memory spike slows down instead of killing a service.
if [ ! -f /swapfile ]; then
  fallocate -l 4G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

cat > /etc/sysctl.d/90-rasd.conf <<'CONF'
vm.swappiness = 10
vm.overcommit_memory = 1
net.core.default_qdisc = fq
net.ipv4.tcp_congestion_control = bbr
net.core.somaxconn = 4096
net.ipv4.tcp_syncookies = 1
net.ipv4.conf.all.accept_redirects = 0
net.ipv4.conf.all.send_redirects = 0
net.ipv4.conf.default.accept_redirects = 0
net.ipv4.conf.all.accept_source_route = 0
net.ipv4.conf.all.log_martians = 1
net.ipv4.tcp_max_syn_backlog = 4096
net.core.netdev_max_backlog = 4096
net.core.rmem_max = 7500000
net.core.wmem_max = 7500000
kernel.dmesg_restrict = 1
kernel.kptr_restrict = 2
kernel.unprivileged_bpf_disabled = 1
fs.suid_dumpable = 0
CONF
sysctl --system >/dev/null

# No core dumps (they can hold secrets), bounded logs, unused network protocols off.
mkdir -p /etc/systemd/coredump.conf.d /etc/systemd/journald.conf.d
printf '[Coredump]\nStorage=none\nProcessSizeMax=0\n' > /etc/systemd/coredump.conf.d/rasd.conf
printf '[Journal]\nSystemMaxUse=500M\n' > /etc/systemd/journald.conf.d/rasd.conf
systemctl restart systemd-journald
printf 'install %s /bin/true\n' dccp sctp rds tipc > /etc/modprobe.d/rasd-unused-net.conf
cat > /etc/logrotate.d/rasd <<'CONF'
/var/log/rasd-*.log {
  weekly
  rotate 8
  compress
  missingok
  notifempty
}
CONF

cat > /etc/cron.d/rasd <<'CONF'
SHELL=/bin/bash
* * * * * root /opt/rasd/infrastructure/vps/watchdog.sh
0 2 * * * root /opt/rasd/infrastructure/vps/backup.sh >> /var/log/rasd-backup.log 2>&1
30 3 * * 0 root docker image prune -f >/dev/null 2>&1; docker builder prune -f --keep-storage 5GB >/dev/null 2>&1
CONF
chmod 644 /etc/cron.d/rasd
