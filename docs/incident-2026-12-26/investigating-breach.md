# Investigating a breach on a Linux server

A practical runbook for checking whether a Linux server (especially one running Docker) has been compromised, and for investigating it if it has. Every command here only **reads** information unless the section says otherwise. Built from a real investigation on 26 December 2026, when a routine setup task turned up a crypto miner that had been running for 23 days and live remote shells in a second site.

**How to use this:** Part 1 is the fast sweep — run it when you want to know "is this server OK right now?". Part 2 is the deeper dig for when something looks wrong. Part 3 is what to do once you've confirmed a break-in. Part 4 is the mindset.

---

## The one idea behind all of it

> **You don't need to recognise malware. You need to know what *normal* looks like on your server, and ask "why?" when something doesn't fit.**

The break-in that started this runbook was found not by a scanner but by noticing that a process called `redis-se` was using 93% of the CPU — on a server that doesn't use Redis. Everything below is a structured way of asking "does this fit?".

---
## The 5 questions you can run yourself

Run these on the server as root. They only read — they change nothing.

#	Question	Command	Worry if…
1	What's using the CPU?	`ps axo pcpu,etime,pid,user,args --sort=-pcpu | head`	Something unrecognised busy for hours
2	What is that program really?	`ls -l /proc/PID/exe	Path contains memfd, /tmp, /dev/shm`
3	What changed in a container?	`docker diff NAME | grep '^A'`	Hidden files in /tmp, /var/tmp; a shell
4	Who is it talking to?	`nsenter -t $(docker inspect -f '{{.State.Pid}}' NAME) -n ss -tnp	A sh/bash/`tor connected out to the internet
5	What do the logs say?	`docker logs NAME | grep -iE 'child_process|wget|curl|/dev/tcp'`	Your app's log contains commands you never wrote



---
# Part 1: The fast sweep

Run these in order as root. Takes a couple of minutes. The automated version of this whole part is `server-check.sh`.

## 1. What is using the processor?

```bash
uptime
ps axo pcpu,etime,pid,user,args --sort=-pcpu | head
```

**What it does:** `uptime` shows the load average (roughly, how many processes are queued for the CPU). `ps ... --sort=-pcpu` lists the busiest processes first.

**What you're looking for:** a process you don't recognise that has been busy for a long time.

**Red flags:**
- Load average staying near (or above) your number of CPU cores when the server should be idle. Check cores with `nproc`.
- A process at high CPU for **hours or days** (`ELAPSED` / `etime` column). The miner here showed `23-01:22:19` — 23 days.
- A **cut-off or odd name**: `redis-se`, `kworker`, `kworkerd`, `kdevtmpfsi`, `kinsing`, `[kthreadd]` with a space. Malware imitates kernel threads and common services.
- A name that **shouldn't be on this server at all** ("why is Redis my busiest process when nothing uses Redis?").

**The catch:** this only catches *loud* malware like miners. Reverse shells and data thieves use almost no CPU and will be invisible here — that's what Part 1 steps 3–5 are for.

## 2. What is that program *really*?

A process can call itself anything. `/proc` tells you the truth. Replace `PID` with the number from step 1.

```bash
ls -l /proc/PID/exe
cat /proc/PID/cgroup
tr '\0' ' ' < /proc/PID/cmdline; echo
```

**What it does:** `/proc/PID/exe` is a link to the actual program file on disk. `cmdline` is the real, full command. `cgroup` tells you whether it's inside a container and which one.

**What you're looking for:** where the program actually lives.

**Red flags:**
- The path contains **`memfd:`** or ends with **`(deleted)`** → the program is running from memory with no file on disk. Legitimate software almost never does this. In the real case: `/proc/3306993/exe -> /memfd:kworkerd (deleted)`.
- The path is in **`/tmp`, `/var/tmp`, `/dev/shm`, `/run`** or a hidden directory. Real services live in `/usr`, `/opt`, `/snap` or a container.
- **Caveat — not every `(deleted)` is bad.** A path like `/usr/bin/python3 (deleted)` usually just means the package was updated while the process kept running. It's the *location* (`memfd`, `/tmp`) that matters, not `(deleted)` alone.

**Confirm what a suspicious binary is** (safe — reads bytes, never runs it):

```bash
# From the host, copy a container's in-memory binary out and fingerprint it:
cat /proc/PID/exe > /root/incident/suspect.bin        # snapshot before it vanishes
sha256sum /root/incident/suspect.bin
strings -n 6 /root/incident/suspect.bin | grep -aiE 'xmrig|randomx|monero|stratum|cryptonight|donate-level' | sort -u
```

**Red flags:** strings like `xmrig`, `randomx`, `monero`, `stratum+tcp`, `cryptonight` → crypto miner. Put the SHA-256 into [VirusTotal](https://www.virustotal.com) to identify it. **Never run the file.**

## 3. What changed inside a container?

Docker knows exactly what files differ from the original image.

```bash
# For every container, running or stopped:
for c in $(docker ps -a --format '{{.Names}}'); do
  echo "== $c"
  docker diff "$c" | grep '^A'
done
```

**What it does:** `docker diff` lists files Added (`A`), Changed (`C`) or Deleted (`D`) since the image was built. Attackers almost always leave files behind.

**What you're looking for:** files an app would never create.

**Red flags:**
- **Hidden files/dirs** (names starting with `.`) in `/tmp`, `/var/tmp`, `/var/lib`, `/dev/shm`. Real examples from this case: `/var/lib/.kworkerd/`, `/var/tmp/.guard`, `/tmp/.cache/java_update`, `/tmp/vite_rce_*.txt`, `/tmp/.usr_6uhq/`.
- Anything new in **`/etc`** (`/etc/ld.so.preload`, `/etc/rc.local`, `/etc/cron.d/*`, `/etc/systemd/system/*`) — these are how malware survives a restart.
- New files in **`/usr/lib`, `/usr/bin`, `/usr/local/bin`** — e.g. `/usr/lib/libproc.so`, a classic rootkit trick to hide processes.

Use `-a` on `docker ps` so you also check **stopped** containers — their files are still on disk and still evidence.

## 4. Who is it talking to? (the single clearest sign)

```bash
# Host-level, all connections:
ss -tnp state established
# Inside a specific container's network:
nsenter -t $(docker inspect -f '{{.State.Pid}}' CONTAINER) -n ss -tnp
```

**What it does:** lists established TCP connections and the process behind each. `nsenter` steps into the container's network namespace so you see *its* connections, which a plain `ss` on the host may not show clearly.

**What you're looking for:** a shell or odd program connected *out* to the internet.

**Red flags:**
- The process behind a connection is **`sh`, `bash`, `dash`, `nc`, `ncat`, `socat`, `python`, `perl`** talking to a public IP. A web app's shell has no business holding an outbound connection. Real example:
  ```
  ESTAB  172.17.0.4:54606  196.81.211.222:443   users:(("bash",pid=3740044,...))
  ```
- A **`tor`** or **i2p** process with outbound connections — malware hides its control channel this way.
- Connections to **port 443 or 80 that aren't your web server** — attackers use common ports to blend into normal traffic. (This is why "no new ports were opened" does *not* mean you're clean.)
- Ignore `127.0.0.1` and private ranges (`10.`, `192.168.`, `172.16–31.`) — those are internal.

## 5. What do the logs say?

```bash
# The app's own stdout/stderr (per container):
docker logs CONTAINER 2>&1 | grep -iE 'child_process|wget|curl|/dev/tcp|Command failed|spawn' | head
# The web server access logs (adjust path), including rotated/compressed ones:
zgrep -ahE '__vite|child_process|/etc/passwd|(wget|curl)(%20|\+)|\$\{jndi|/dev/tcp' /var/log/nginx/*access* | tail
```

**What it does:** searches your app log and web logs for the fingerprints of command-injection and remote-code-execution attacks.

**What you're looking for:** commands in a log that should only ever contain normal app output or web requests.

**Red flags:**
- Your **app's own log** contains shell commands (`wget`, `curl`, `child_process`, `spawn`, `/dev/tcp`) you never wrote → the app is running attacker input.
- Web log entries with `__vite-browser-external`, `child_process`, `../../etc/passwd`, `${jndi:` (Log4Shell), or URL-encoded `wget`/`curl`.
- **Context matters:** random attack requests hit every public server constantly and mean nothing on their own. What matters is whether one **succeeded** — a `200` or `500` response to an attack URL, or a matching command appearing in the app log right after.

---

# Part 2: Digging deeper

If Part 1 turned up something, these build the full picture. Still read-only.

## Tie a process to its container

```bash
cat /proc/PID/cgroup          # shows docker-<id> if containerised
docker inspect -f '{{.Name}} {{.Config.Image}}' <id-from-cgroup>
```

The miner's parent chain (`cat /proc/PID/status | grep PPid`, repeated) led back to `npm run production` inside a specific container — proving it came in through that web app, not the host.

## Find persistence (how it survives a reboot)

```bash
cat /etc/ld.so.preload 2>/dev/null          # should not exist; if it does, read what it loads
for u in $(cut -d: -f1 /etc/passwd); do crontab -l -u "$u" 2>/dev/null | sed "s/^/$u: /"; done
ls -la /etc/cron.d /etc/cron.daily /etc/cron.hourly
systemctl list-unit-files --state=enabled
find /etc/systemd/system /etc/cron.d /etc/rc.local /usr/local/bin -mtime -30 -type f 2>/dev/null
cat /root/.bash_history   # attackers sometimes forget to clear it
```

**Red flags:** a cron job or systemd service you didn't create (this case had `/etc/cron.d/kworkerd` with `@reboot ... /var/lib/.kworkerd/run`), a populated `/etc/ld.so.preload`, startup files changed in the last 30 days that you can't account for.

## Find recently changed files

```bash
# Files changed in a time window (narrow it to when you suspect the break-in):
find /etc /root /usr/local /var/www /opt /home -xdev \
  -newermt '2026-12-03 00:00' ! -newermt '2026-12-04 00:00' \
  -not -path '*/node_modules/*' -printf '%T+ %p\n' 2>/dev/null | sort
```

**What it does:** lists files modified in a date range, newest-modified timestamp first.

**Watch out:** attackers can fake timestamps (`touch`), so a clean result here is weak evidence, but anything it *does* show in a suspicious window is a strong lead. Combine with `docker diff` (Part 1 step 3) which doesn't depend on timestamps.

## Who has logged in, and who *can*

```bash
last -i | head -40                                  # successful logins, with IPs
lastb -i | head                                     # failed logins (if enabled)
ssh-keygen -lf /root/.ssh/authorized_keys           # every key that can log in as root
awk -F: '$3==0 {print $1}' /etc/passwd              # every account with root (uid 0)
grep -ahoE 'Accepted [a-z]+ for [^ ]+ from [^ ]+' /var/log/auth.log* | sort | uniq -c | sort -rn
grep -acE 'Failed password|Invalid user' /var/log/auth.log
sshd -T | grep -E '^(passwordauthentication|permitrootlogin)'
```

**What you're looking for:** logins and access you can't account for.

**Red flags:**
- An **SSH key in `authorized_keys` you don't recognise** — anyone holding its private half can log in as root. Check the comment on each key (`ssh-keygen -lf` shows it) against keys on your own machines.
- **More than one account with uid 0** (root power). There should normally be just `root`.
- A successful login from an IP that isn't you. (Mind false alarms: a VPN makes *your own* logins appear from unfamiliar countries. In this case, logins from Germany were the owner on a VPN.)
- `passwordauthentication yes` + a high **failed-attempt count** (this server had 70,000+) — you're being brute-forced and should switch to keys only.

**Tip for confirming "was that login me?":** match the key fingerprint used (`grep 'Accepted publickey' /var/log/auth.log*` shows `SHA256:...`) against `ssh-keygen -lf ~/.ssh/yourkey` on your own machine. If every login used *your* key, that's reassuring; an unknown fingerprint is not.

## Spot a container running in an unsafe way

```bash
for c in $(docker ps --format '{{.Names}}'); do
  docker top "$c" -eo pid,args | grep -E 'vite|next dev|nodemon|--reload|tsx server' | grep -v esbuild
done
```

**Red flag:** a **development server exposed to the public** (`vite`, `next dev`, `nodemon`, `webpack serve`, `flask run`, `tsx server.ts` with Vite). Dev servers compile and run code on request and are a common entry point — one of the two break-ins here came straight through a public Vite dev server.

---

# Part 3: If you confirm a break-in

**Order matters. Stopping things first destroys evidence that only exists in memory.**

1. **Record first (volatile evidence vanishes on stop):**
   ```bash
   mkdir -p /root/incident; cd /root/incident
   docker top CONTAINER -eo pid,ppid,user,lstart,args > CONTAINER-processes.txt
   nsenter -t $(docker inspect -f '{{.State.Pid}}' CONTAINER) -n ss -tunap > CONTAINER-connections.txt
   docker diff CONTAINER > CONTAINER-changed-files.txt
   docker logs -t CONTAINER 2>&1 | gzip > CONTAINER-logs.gz
   cp /proc/PID/exe miner.bin   # the in-memory binary, before it's gone
   ```
2. **Disconnect, don't kill yet** — cuts the attacker off while leaving the processes alive to examine:
   ```bash
   docker network disconnect bridge CONTAINER
   ```
3. **Copy out the attacker's files** (never run them):
   ```bash
   docker cp CONTAINER:/var/lib/.kworkerd ./evidence-kworkerd
   ```
4. **Stop** the container (`docker stop`). Don't `docker rm`/`prune` until you're sure you have everything — the first investigation here lost nothing, but deletion is irreversible.
5. **Replace every secret** the compromised app could read (API keys, DB passwords, tokens) — do it from a clean machine, and check each service's usage/billing for abuse.
6. **Find the way in** before putting anything back. Patch the vulnerable framework, close the dev server.
7. **Rebuild from clean source**, don't clean-and-reuse. A compromised container (or host) can't be trusted again. After a host-level breach, rebuild the server.
8. **Report, don't retaliate.** Attacking the source IPs is illegal (UK Computer Misuse Act) and they're almost always relays or other victims. Report to your host's abuse team and, if you wish, the police. Preserve `/root/incident` unchanged.
9. **If personal data was exposed**, check your legal duty — UK GDPR gives **72 hours** from awareness to report a qualifying breach to the [ICO](https://ico.org.uk/for-organisations/report-a-breach/).

---

# Part 4: Why the "obvious" checks miss it

The instinct is to run `w` or `last` and, seeing only yourself, conclude the server is fine. That's exactly the trap here:

| What you check | Why it showed nothing |
| --- | --- |
| `w`, `who`, `last` | These list people who **log in**. The attackers made the *website* connect **out** to them, so they never logged in — nothing to show |
| Open / listening ports | No new port was opened. The connections went **outward**, on port 443, like normal web traffic |
| The websites themselves | Both still worked perfectly; the miner was built to stay hidden |
| Searching for `POST` requests | The web attack used `GET`, not `POST` |
| Failed SSH logins | Irrelevant — the attackers came through the web apps, not SSH |

**The takeaway:** absence of evidence in the login tools is not evidence of absence. A compromise that comes through an application leaves its traces in **processes, outbound connections, and changed files** — Parts 1–2 — not in the login history.

---

## Practise with a safe drill
This starts a harmless program from a suspicious location, so you can answer **What is that program really?** and catch it:

```bash
cp /bin/sleep /tmp/drill; /tmp/drill 300 &
rm /tmp/drill
```




# Quick reference card

| Want to know | Command |
| --- | --- |
| Busiest processes | `ps axo pcpu,etime,pid,user,args --sort=-pcpu \| head` |
| What a process really is | `ls -l /proc/PID/exe` and `tr '\0' ' ' </proc/PID/cmdline` |
| Is it in a container? | `cat /proc/PID/cgroup` |
| Identify a binary | `strings -n6 file \| grep -aiE 'xmrig\|monero\|stratum'` + VirusTotal the SHA-256 |
| Files changed in a container | `docker diff NAME \| grep '^A'` |
| A container's connections | `nsenter -t $(docker inspect -f '{{.State.Pid}}' NAME) -n ss -tnp` |
| App log for injected commands | `docker logs NAME 2>&1 \| grep -iE 'child_process\|wget\|curl\|/dev/tcp'` |
| Web log for attacks that worked | `zgrep -ahE '__vite\|child_process\|/etc/passwd' /var/log/nginx/*access*` |
| Keys that can log in as root | `ssh-keygen -lf /root/.ssh/authorized_keys` |
| Recent logins with IPs | `last -i \| head` |
| Persistence mechanisms | `cat /etc/ld.so.preload`; `crontab -l`; `ls /etc/cron.d /etc/systemd/system` |

**And the golden rule again:** learn what normal looks like on *your* server, and investigate anything that doesn't fit. A clean result from any of these never *proves* safety — good malware hides from tools running on the same machine — but routine checks catch the common attacks, and these were common attacks.
