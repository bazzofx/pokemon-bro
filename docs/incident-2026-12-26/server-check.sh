#!/bin/bash
# Read-only check for signs of a break-in on a Linux server that runs Docker.
# It changes nothing and saves nothing. Run it as root.
#   [!!] = look at this now    [??] = check that you recognise it    [ok] = nothing found
# A clean result does not prove that a server is clean: malware can hide itself.

export LC_ALL=C
HIDDEN='kworkerd|xmrig|ld\.so\.preload|libproc|/etc/rc\.local|/etc/cron\.[a-z]+/|/(tmp|var/tmp|dev/shm|var/lib)/\.[^/]+|/tmp/[^ ]*(rce|\.sh$)'

title() { printf '\n== %s\n' "$1"; }
bad()   { printf '[!!] %s\n' "$1"; }
ask()   { printf '[??] %s\n' "$1"; }
ok()    { printf '[ok] %s\n' "$1"; }
indent() { cut -c1-170 | sed 's/^/       /'; }

title "1. What is using the processor?"
echo "       load: $(cut -d' ' -f1-3 /proc/loadavg) on $(nproc) processor(s)"
busy=$(ps axo pcpu,etimes,pid,user,args --sort=-pcpu --no-headers | awk '$1 > 40 && $2 > 600')
if [ -n "$busy" ]; then bad "Busy for over 10 minutes (CPU %, seconds, PID, user, command):"; indent <<<"$busy"
else ok "Nothing has been busy for more than 10 minutes"; fi

title "2. Programs running from memory or a temporary folder"
found=""
for p in /proc/[0-9]*; do
  exe=$(readlink "$p/exe" 2>/dev/null) || continue
  case "$exe" in
    /memfd:*|/tmp/*|/var/tmp/*|/dev/shm/*) found+="PID ${p#/proc/}  $exe  $(tr '\0' ' ' <"$p/cmdline")"$'\n' ;;
  esac
done
if [ -n "$found" ]; then bad "Real programs do not run from here:"; indent <<<"$found"
else ok "None"; fi

title "3. Remote shells"
shells=$(ps axo pid,lstart,args --no-headers | grep -E '/dev/tcp/|(^| |/)(ba|da)?sh -i( |$)|(^| )(nc|ncat|socat) .*(-e|exec)' | grep -v grep)
if [ -n "$shells" ]; then bad "Interactive shells that a website should never start:"; indent <<<"$shells"
else ok "None"; fi

title "4. Containers: files added since they were created"
if command -v docker >/dev/null; then
  # Stopped containers are included, because their files are still there.
  for c in $(docker ps -a --format '{{.Names}}'); do
    hits=$(docker diff "$c" 2>/dev/null | grep '^A' | grep -E "$HIDDEN")
    if [ -n "$hits" ]; then
      bad "$c ($(docker inspect -f '{{.State.Status}}' "$c")): $(wc -l <<<"$hits") suspicious files, such as"
      head -5 <<<"$hits" | indent
    else ok "$c"; fi
  done

  title "5. Containers: connections to outside addresses"
  for c in $(docker ps --format '{{.Names}}'); do
    pid=$(docker inspect -f '{{.State.Pid}}' "$c")
    out=$(nsenter -t "$pid" -n ss -Htnp state established 2>/dev/null |
      awk '$4 !~ /^(\[?::ffff:)?(127|10|192\.168|172\.(1[6-9]|2[0-9]|3[01]))\./ && $4 !~ /^\[::1\]/ {print $4, $5}' | sort -u)
    if grep -qE '"(ba|da)?sh"|"tor"' <<<"$out"; then bad "$c: a shell or Tor is connected to the internet:"; indent <<<"$out"
    elif [ -n "$out" ]; then ask "$c: do you know why it connects here?"; indent <<<"$out"
    else ok "$c"; fi
  done

  title "6. Containers: development servers open to visitors"
  for c in $(docker ps --format '{{.Names}}'); do
    dev=$(docker top "$c" -eo pid,args 2>/dev/null | grep -E 'next dev|vite( |$)|webpack.*serve|nodemon|tsx (watch|server)|flask run|--reload' | grep -v esbuild)
    [ -n "$dev" ] && { ask "$c: is this a development server?"; head -2 <<<"$dev" | indent; }
  done
fi

title "7. Ways to survive a restart"
if [ -s /etc/ld.so.preload ]; then bad "/etc/ld.so.preload is in use, which is a common way to hide malware:"; indent </etc/ld.so.preload
else ok "/etc/ld.so.preload is not in use"; fi
echo "       Scheduled jobs (do you recognise each one?):"
for u in $(cut -d: -f1 /etc/passwd); do crontab -l -u "$u" 2>/dev/null | grep -vE '^\s*(#|$)' | sed "s/^/$u: /"; done | indent
new=$(find /etc/systemd/system /etc/cron.d /etc/cron.daily /etc/cron.hourly /etc/rc.local /usr/local/bin -type f -mtime -30 2>/dev/null)
if [ -n "$new" ]; then ask "Startup files changed in the last 30 days:"; indent <<<"$new"
else ok "No startup files changed in the last 30 days"; fi

title "8. Who can log in, and who has?"
[ "$(sshd -T 2>/dev/null | awk '$1=="passwordauthentication"{print $2}')" = yes ] && bad "SSH accepts passwords, so anyone can keep guessing"
extra=$(awk -F: '$3==0 && $1!="root"{print $1}' /etc/passwd)
[ -n "$extra" ] && bad "Other accounts with full root power: $extra"
echo "       Keys that can log in as root:"
ssh-keygen -lf /root/.ssh/authorized_keys 2>/dev/null | indent
echo "       Successful logins in the current and previous log (count, method, user, address):"
grep -ahoE 'Accepted [a-z]+ for [^ ]+ from [^ ]+' /var/log/auth.log /var/log/auth.log.1 2>/dev/null |
  awk '{print $2, $4, $6}' | sort | uniq -c | sort -rn | head -12 | indent
echo "       Failed attempts in the current log: $(grep -acE 'Failed password|Invalid user' /var/log/auth.log 2>/dev/null)"

title "9. Attacks in the web log"
hits=$(zgrep -ahE '__vite-browser-external|child_process|/dev/tcp|/etc/passwd|(wget|curl)(%20|\+)|\$\{jndi' /var/log/nginx/*access* 2>/dev/null | grep -E '" (200|101|500) ')
if [ -n "$hits" ]; then
  bad "$(wc -l <<<"$hits") attack requests that the server answered. Per day:"
  sed -E 's/.*\[([^:]+):.*/\1/' <<<"$hits" | sort | uniq -c | tail -14 | indent
else ok "No common attack patterns were answered"; fi

title "10. Disk"
df -h / | tail -1 | indent
echo
