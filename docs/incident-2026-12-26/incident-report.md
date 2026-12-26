# Server compromise: incident report and lessons learned

**Server:** `gameserver` (Linode, 172.236.21.180) · **Found:** 26 December 2026 · **Status:** contained, not yet fully recovered

*All times are UTC. Prepared by Claude Code from the server's logs and saved evidence. Private: it contains login addresses and security weaknesses that are still open.*

## Summary

Two websites on the server were broken into through flaws in how they were built and run. Attackers could run any command inside both containers, as that container's root user.

| Website | How they got in | What they did | Exposed for |
| --- | --- | --- | --- |
| `girasolsocial` | A Vite development server was open to the public | Leaked the Gemini API key and opened remote shells | 29 days, from 27 November |
| `xheaders` | Most likely the React2Shell flaw in Next.js 15.2.4 | Ran a hidden crypto miner that used 93% of the processor | 23 days, from 3 December |

- **Contained:** both containers were stopped at 02:55 on 26 December, 15 minutes after the miner was found. The server's load fell from about 1.0 to 0.1.
- **The server itself:** no sign was found that attackers got out of the containers. This can't be proved completely.
- **Most urgent now:** revoke the Gemini key, turn off SSH password logins, and decide by **29 December, 02:40** whether personal data was involved.

# Part 1: The incident

## Timeline

| Time (UTC) | Site | Event |
| --- | --- | --- |
| 24 Jul 23:38 | xheaders | First probe typical of the Next.js flaw. It failed |
| 27 Nov 13:09 | girasolsocial | First attempt found to run commands through Vite |
| **27 Nov 16:09** | girasolsocial | **First confirmed break-in:** the attacker's test file was written |
| 2 Dec 23:39 | girasolsocial | A command ran as root in the container, and the app's settings, including the Gemini key, were printed to the log |
| **3 Dec 01:17** | xheaders | **Miner installed,** with a library to hide it and three ways to restart |
| 4 to 23 Dec | xheaders | 13 more malware downloads were attempted. All failed |
| 17 Dec 14:12 | girasolsocial | Remote shell opened to 196.81.211.222, with a second at 14:57 |
| 17 Dec 14:58 | girasolsocial | Files added, including what looks like a Monero wallet address |
| 21 Dec 10:41 | girasolsocial | Two remote shells opened to 105.157.105.121 |
| **26 Dec 02:40** | both | **Miner found.** The shells were found minutes later |
| 26 Dec 02:54 | both | Evidence saved |
| 26 Dec 02:55 | both | Containers stopped, which closed every connection |
| 26 Dec 03:20 | both | Containers deleted |

## How they got in

### girasolsocial: a development server in public

The site ran `tsx server.ts` with Vite in development mode. A development server compiles code on request and is only meant for your own computer. Attackers sent a web address containing code, and Vite ran it.

This is the start of a real request from the web log, shortened:

```text
GET /@id/__vite-browser-external:`);}});import.meta.glob('/no-such-file', {eager: new Function`...child_process...spawn(...)
```

On 17 December, the attacker checked the Vite version and had a shell three seconds later. The web log holds 281 attack requests that the server answered, and more arrived on 26 December.

**Confidence: high.** The logs show the requests, the commands and the results.

### xheaders: an outdated Next.js

The site ran Next.js 15.2.4. Versions of 15.2 before 15.2.6 are open to **React2Shell** (CVE-2025-55182), which lets a visitor run commands without logging in, if the site uses the App Router.

**Confidence: medium to high.** The logs prove that commands ran through the Next.js server, and the version is in the affected range. The original request is not in the logs that were kept.

## What the attackers did

**On xheaders:**

- Ran XMRig, a crypto miner, from memory so that no program file was left on disk. It was disguised as `redis-se` and `kworkerd`.
- Communicated through Tor. Its control address is on I2P, another hidden network.
- Set itself to restart through a scheduled job, a system service and a startup file.
- Loaded a library, `libproc.so`, into every program. This is a common way to hide malware. It didn't suit the container's older system, so new shells crashed, which is why the 13 later attacks failed.

**On girasolsocial:**

- Confirmed root access inside the container several times.
- Printed the app's settings, including the Gemini API key.
- Kept four remote shells open. What was typed into them is not known.

## Did they reach the server itself?

**No sign of it was found.** These checks came back clean:

- No malware files in the main system folders, and no hidden startup library.
- No unknown scheduled jobs or system services.
- No unexplained programs running outside the containers.
- Neither container had special privileges or access to the server's folders.
- Every SSH key login in the kept logs used the owner's key, apart from the photo bot's own key on 26 December.

The 15 November key change looked suspicious at first, but matched a deploy key created on the owner's PC one minute earlier. The other unfamiliar addresses fit the owner's use of a German VPN.

**What can't be ruled out:** someone with full control can erase their traces, SSH logs only go back to late November, and web logs to 12 December.

## What has been done

- [x] Saved processes, connections, logs and malware samples to `/root/incident`
- [x] Stopped and deleted both containers
- [x] Replaced the photo bot's root login with one that can only upload photos
- [x] Checked the other running containers for the same malware. None was found

## Next steps

### Today

- [ ] **Revoke the Gemini API key** and check its usage and billing since 27 November.
- [ ] **Replace the AbuseIPDB key** and any other secret either app could read.
- [ ] **Turn off SSH password logins.** There were 70,848 failed attempts in the current log alone. First make sure your key works on every device you use, and keep a second session open while you do this:

```bash
printf 'PasswordAuthentication no\nPermitRootLogin prohibit-password\n' > /etc/ssh/sshd_config.d/00-no-passwords.conf
sshd -t && systemctl reload ssh
sshd -T | grep -E '^(passwordauthentication|permitrootlogin)'
```

- [ ] **Decide whether personal data was involved.** `xheaders` handles email headers and IP addresses that visitors submit. If people could be at risk, UK law gives you 72 hours from finding out to tell the [ICO](https://ico.org.uk/for-organisations/report-a-breach/), so by about 02:40 on 29 December.
- [ ] **Copy the evidence off the server.** Don't unpack it on your PC, because it contains live malware:

```powershell
ssh -i C:\Users\joker\.ssh\paulob2 root@172.236.21.180 "tar czf /root/incident.tgz -C /root incident"
scp -i C:\Users\joker\.ssh\paulob2 root@172.236.21.180:/root/incident.tgz .
```

### This week

- [ ] **Delete the old images** `xheaders_v2`, `xheaders` and `girasolsocial_v1.4`, so they can't be started by mistake. They have the same flaws and may contain the old keys.
- [ ] **Check that GitHub deployments can't bring the old versions back.**
- [ ] **Update the four other sites on Next.js 15.2.4:** `phishing-training`, `port-hunter`, `cyber-siege` and `typetopatch`. They may have the same flaw. The minimum fix is 15.2.6, but a newer supported release is better.
- [ ] **Replace `vite preview` on `bugwitcher`** with a normal web server such as nginx.
- [ ] **Rebuild girasolsocial and xheaders** from clean source code. Review the code first.
- [ ] **Remove access you don't need:** the `paulob@dev.com` key if you don't recognise it, and the `webmaster` account if it is unused.

### This month

- [ ] **Move to a new server.** After a break-in, rebuilding from clean code is the only way to be sure.
- [ ] **Limit the GitHub deploy key,** which currently has full root access.
- [ ] **Run each container with fewer rights** (see Part 2).
- [ ] **Free some disk space.** It is 95% full, and a full disk stops logs being written.

## Technical indicators

Use these to search other systems or report the attackers. Don't visit the addresses.

> **Report, don't retaliate.** Scanning or attacking any of these addresses is a criminal offence under the Computer Misuse Act, even when the system attacked you first, and even the control address. They are almost certainly relays or other victims' machines, not the attackers' own computers, so an attack would hit an innocent third party. The lawful response is to report them: send the addresses and times to Linode's abuse team (abuse@linode.com) and, if you report the crime, to [Action Fraud](https://www.actionfraud.police.uk/). Keep the evidence unchanged for them.

| Type | Value |
| --- | --- |
| Miner (SHA-256) | `90e89436baf14dfb5c8dd907f41e49e8b8f87caef4d8c49a2e85a3cc2b41d62a` |
| `guard` (SHA-256) | `e0a01ab56b51ac3d2d8259a16743d923c99e0ea56cfff2d29c00082bbcb6e2e6` |
| `libproc.so` (SHA-256) | `052a1d01204ba36631e4eee8250e64025ce9e1df0df0b9764ab50fcab50d9ec5` |
| Remote shell addresses | `196.81.211.222` (ports 443, 4999), `105.157.105.121` (443), `105.155.114.195` (443, attempted) |
| Remote shell domain | `path1.redirectmeplease.online` |
| Control address | `ea7npfskbci63gnlk4vwb5bxoqh7ihx5tpxg2zfip7qpoae6hc7a.b32.i2p` |
| Malware downloads | Subdomains of `turbo-gateway.com`, a public file gateway |
| Files | `/var/lib/.kworkerd/`, `/var/tmp/.guard`, `/usr/lib/libproc.so`, `/etc/cron.d/kworkerd`, `/tmp/vite_rce_*.txt`, `/tmp/.vdu-*.txt`, `/var/tmp/.usr_6uhq/` |

Other addresses in the web log may be relays that hide the attacker, so they are weaker leads.

# Part 2: Lessons learned

## How it was found

It was partly luck. The task was to secure the photo upload, not to look for a break-in.

1. **I listed the busiest programs** while checking an SSH login. One line stood out:

```text
%CPU %MEM USER      ELAPSED  COMMAND
93.6 14.4 root  23-01:22:19  redis-se
```

2. **Three things were wrong with it.** It had used 93% of the processor for 23 days, the name was cut short, and nothing on this server was known to use Redis.
3. **I asked Linux what the program really was.** The answer, `/memfd:kworkerd (deleted)`, meant it was running from memory with no file on disk. Normal programs don't do that.
4. **I searched the program for known words** and found `xmrig`, `randomx` and `monero`, which are all to do with mining.
5. **I ran the same checks on every other container.** That is how the remote shells in girasolsocial were found. They used almost no processor time, so they would never have shown up in step 1.

**What I missed:** my first look at the server, eight minutes earlier, showed a steady load of about 1.0 on a one-processor server with little traffic. That was the miner, and I didn't question it.

> **The main lesson:** you don't need to recognise malware. You need to know what normal looks like, and ask "why?" when something doesn't fit.

## Check it yourself in five questions

Run these on the server as root. They only read information.

### 1. What is using the processor?

```bash
uptime
ps axo pcpu,etime,pid,user,args --sort=-pcpu | head
```

**Worry if** something you don't recognise has been busy for hours, or the load stays near the number of processors when the sites are quiet.

### 2. What is that program really?

A program can call itself anything, but `/proc` shows the real file. Replace `PID` with the number from question 1.

```bash
ls -l /proc/PID/exe
cat /proc/PID/cgroup
```

**Worry if** the path contains `memfd`, `/tmp`, `/var/tmp` or `/dev/shm`. The second command shows whether it belongs to a container. `(deleted)` after a normal path such as `/usr/bin/python3` usually just means the program was updated.

### 3. What has changed inside the container?

```bash
docker diff CONTAINER | grep '^A'
docker top CONTAINER -eo pid,lstart,args
```

**Worry if** you see hidden files (names starting with a dot) in `/tmp`, `/var/tmp` or `/var/lib`, anything new in `/etc`, or `sh -i`. A website should never start an interactive shell.

### 4. Who is it talking to?

```bash
nsenter -t $(docker inspect -f '{{.State.Pid}}' CONTAINER) -n ss -tnp
```

**Worry if** a shell (`sh` or `bash`) or `tor` is connected to an outside address. This is the clearest sign of all.

### 5. What do the logs say?

```bash
docker logs CONTAINER 2>&1 | grep -iE 'child_process|wget|curl|/dev/tcp|Command failed' | head
zgrep -ahE '__vite|child_process|/etc/passwd|wget|curl' /var/log/nginx/*access* | tail
```

**Worry if** your app's own log contains commands you didn't write. Attack requests in the web log are normal on any public server. What matters is whether one worked.

## Why the usual checks missed it

| You might check | Why it showed nothing |
| --- | --- |
| `w`, `who`, `last` | They list people who log in. The attackers made the website connect **out** to them, so they never logged in |
| Open ports | No new port was opened. The connections went outwards, to port 443 like normal web traffic |
| The websites | Both still worked, and the miner was built to stay hidden |
| Searching for `POST` requests | The Vite attack used `GET` |
| Failed SSH logins | The attackers came through the websites, not SSH |

## The check script

`server-check.sh`, next to this report, runs all of these checks and more in about 40 seconds. It changes nothing. From PowerShell, in this folder:

```powershell
Get-Content -Raw server-check.sh | ssh -i C:\Users\joker\.ssh\paulob2 root@172.236.21.180 "tr -d '\r' | bash"
```

- `[!!]` means look at this now, `[??]` means check that you recognise it, and `[ok]` means nothing was found.
- It was tested against the evidence saved from both hacked containers and flagged them both.
- On 26 December, after the containers were deleted, it still reported two problems: SSH password logins and the Vite attack requests.
- A clean result is not proof. Good malware can hide from tools that run on the same server.

**Practise with a safe fake.** This starts a harmless program from a suspicious place. Run the check script while it is running, and look for it in section 2:

```bash
cp /bin/sleep /tmp/drill; /tmp/drill 300 &
rm /tmp/drill
```

Run the second line when you have finished.

## If it happens again

Work in this order. Stopping things first destroys evidence.

1. **Record** processes, connections and logs, because they vanish when a container stops.
2. **Disconnect** it: `docker network disconnect bridge CONTAINER`. The attacker is cut off, but the processes stay for you to examine.
3. **Copy** the suspicious files and logs somewhere safe.
4. **Stop** the container. Don't delete it until you are sure you have everything.
5. **Replace every secret** it could read, from a different computer.
6. **Find the way in** before you put anything back online.
7. **Rebuild** from clean code. Never clean up and reuse a hacked container.

## How to prevent it

**Would have stopped these two attacks:**

- **Never run a development server in public.** Warning signs in a start command are `vite`, `next dev`, `nodemon`, `tsx server.ts` with Vite inside, and `--reload`. Build the site and serve the result.
- **Update frameworks quickly.** Turn on GitHub's Dependabot alerts for every project, and run `npm audit` before you deploy.

**Would have limited the damage:**

- **Run containers with fewer rights.** This is a starting point to test with each app:

```bash
docker run -d --name myapp --user 1000:1000 --read-only --tmpfs /tmp:noexec \
  --cap-drop ALL --security-opt no-new-privileges --cpus 0.5 --memory 512m myapp
```

- **Keep secrets out of the browser build.** Vite puts any variable starting with `VITE_` into code that visitors can read, so `VITE_GEMINI_API_KEY` may have been visible without any hacking. Keep keys on the server under another name, and set a spending limit.

**Would have found it sooner:**

- **Turn on processor alerts** in the Linode control panel, at a level well below 90%. The miner ran at 93% for 23 days.
- **Run the check script every week,** and after every deployment.
- **Keep logs for longer.** Web logs were kept for 14 days, so the xheaders break-in had already gone.

## Weekly checklist

- [ ] Run `server-check.sh` and look into every `[!!]` and `[??]`
- [ ] Compare the load with last week's
- [ ] Check that you recognise every SSH login, key and scheduled job
- [ ] Review Dependabot alerts and update anything critical
- [ ] Check API usage and billing for anything unexpected
- [ ] Check free disk space

## Where the evidence is

`/root/incident` on the server (46 MB). It includes live malware and logs that contain the leaked Gemini key, so don't share it until that key is revoked.

## Sources

- [Vercel: React2Shell security bulletin](https://vercel.com/kb/bulletin/react2shell)
- [Google Cloud: attackers using React2Shell](https://cloud.google.com/blog/topics/threat-intelligence/threat-actors-exploit-react2shell-cve-2025-55182)
- [ICO: report a breach](https://ico.org.uk/for-organisations/report-a-breach/)
