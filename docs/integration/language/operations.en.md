# Operating Marvin

[Install, connect and fly](../../../README.en.md) · [Screenshots](README.md)

## Updates and offline recovery

Open **Settings → Application** in installed Marvin. Stable and Preview track different channels. Stable checks every 12 hours, Preview every 30 minutes. If no Stable release has been published, select Preview to receive preview builds. Review the version history, including important changes across skipped versions. The release signature protects the manifest. Signed English notes are tied to the same release. Use the original release link for older notes available only in Russian.

Download the package and wait for verification. Save your work before confirming a restart. A prepared package remains available offline. Let the progress window finish. Marvin stages the profile, verifies startup and restores the previous build and profile if verification fails. If interrupted, reopen **Marvin Recovery** (Восстановление Marvin) from Start. Keep the local update directory and backup intact. If recovery cannot finish, save the diagnostic report and check the last confirmed step before retrying. Redact identifying details before sharing it.

Portable copies are updated manually. Exit the running instance, back up its profile, extract the full new archive into a separate directory and run the new executable. Avoid opening a migrated working profile with an older build.

## Test a pull request

1. Install the [GitHub CLI](https://cli.github.com/), sign in with `gh auth login` and verify that the account can read Actions artifacts for Troyevv/Marvin. Use the installed version of Marvin. Select **Settings → Application → PR Testing**. An older installed supervisor may label this **Настройки → Приложение → Приёмка pull request**.
2. Select the official repository PR. Check the head and merge SHA and the CI result. A ZIP can appear before the full gate completes. Only test revisions you trust. The candidate executes local code and receives a copy of your data.
3. Choose **Prepare build**. Marvin checks the Actions digest, internal checksums, revision, storage compatibility and isolation before stopping the production runtime. If preparation fails, read the diagnostic and leave the original profile in place.
4. Choose **Start PR** separately. Verify the test marker. Check that language, theme and saved objects were inherited. Switch the language in Settings and reopen the panel. The test profile has independent permissions. Production Dot subscriptions are isolated. Their leases continue to age. Some older builds run locally without the tunnel. A compatible build can still make real external calls if you permit them.
5. Record checks and observations locally. Closing the supervisor window during a test minimizes it. Choose **Return to production… → Confirm return**. If return cannot be confirmed, use the normal Marvin shortcut and verify the return in the supervisor. Confirm that the original profile still has its own language, settings and history.
6. Verified downloads remain under `%LOCALAPPDATA%\Marvin\pr-testing\cache`. The local session report is `acceptance.json` in the parent folder. A test verdict does not merge the PR.

## Media

Start playback in a player that publishes a Windows media session. Open **Media** or press **Ctrl+Alt+P** for the overlay. Marvin follows the source that started playing. Pin one in the player menu to keep it selected. If a control is unavailable, check whether the selected player supports the action. Volume needs an unambiguous audio session. Track names and artwork come from the player.

Use Media settings to change the shortcut and notification behavior. Listening history is recorded locally by default. Pause collection or clear the current profile’s history there. Existing backups may still contain earlier entries.

## Marvin Server

Server is optional. It runs independently of Desktop and uses its own language and permissions. Use a dedicated Debian 13 amd64 system with systemd, local storage and a trusted operator. Test in a disposable VM first. Keep MCP bound to loopback. Never forward port 8766 to the internet.

### Install and verify

Use a trusted Linux build host with Git and uv. Set `approved_commit` to the independently reviewed commit SHA. Start from a clean checkout.

```bash
set -eu
test "$(git rev-parse HEAD)" = "${approved_commit:?}"
test -z "$(git status --porcelain)"
out=$(mktemp -d)/bundle
bash packaging/server/deploy/build.sh "$out"
bash packaging/server/deploy/verify.sh "$out"
cat "$out/SHA256SUMS"
```

Expect successful tools/list and tools/call checks. Transfer the installer, archive and checksums privately to a root-only directory on the server. Verify both hashes and the revision over an independent trusted channel. Keep the previous package for recovery. Check free space, service names, ports 8766 and 8767 and the deployment paths. Install the Debian prerequisites listed in the [deployment reference](../Marvin-Server/Deployment.md). With the verified values in `installer_sha`, `archive_sha` and `approved_commit`, run as root in the package directory.

```bash
set -eu
archive="marvin-server-${approved_commit:?}.tar.gz"
printf '%s  %s\n' "${installer_sha:?}" install.py "${archive_sha:?}" "$archive" | sha256sum -c -
/usr/bin/python3 -I install.py "$archive" "$archive_sha"
test "$(cat /opt/marvin-server/current/REVISION)" = "$approved_commit"
systemctl is-active marvin-server.service
runuser -u marvin -- /opt/marvin-server/current/marvin-serverctl policy list
```

On first setup, review each proposed grant. Press Enter to skip. Enabling basic reads does not authorize changes, Linux administration or a public endpoint. Reinstalling preserves previous decisions. Connect a dedicated tunnel only after verifying the local service and workspace. If first setup was interrupted, retry with the same verified package. Preserve the data directory and original route key.

The installed language preference is `/opt/marvin-server/ui-language.json`. As the administrator, save `{"language":"en"}` or `{"language":"ru"}` as a root-owned regular file readable by the service accounts, mode 0644. It contains no credentials. Restart the affected Server and review services during a maintenance window. Standalone Server uses the same JSON file in its own profile. Desktop always uses the local UI language.

### Connect a PC and review access

Open Desktop connection settings and start pairing. On the server use the verified installer with `/usr/bin/python3 -I install.py --desktop`. Confirm the device only after comparing the displayed fingerprint using a trusted channel. Select the server connection mode on Desktop. Find the device by ID and check an allowed read. Revoke a lost PC separately. An offline PC cannot execute calls. If the connection drops after sending an action, check the outcome before trying again.

Configure n8n separately with a private HTTPS owner page and the required permissions. Review the exact workflow parameters before approving a change. Verify an uncertain outcome in n8n. Administrative sessions and one-time root scripts require additional setup and explicit approval. A root script has full control over the host. Stopping it cannot reverse changes already made.

Detailed operator references in Russian cover [deployment and rollback](../Marvin-Server/Deployment.md), [pairing](../Marvin-Server/P5.md), [n8n](../Marvin-Server/P2-home.md) and [Linux access](../Marvin-Server/Linux-shell.md).
