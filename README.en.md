[Русский](README.md) · [English](README.en.md)

# Marvin

Manage your Windows PC, follow your flight in Elite Dangerous and control music without leaving the game. Connect ChatGPT if you want help interpreting a reading or preparing an action. You decide what Marvin can share and what may run.

**[Download for Windows x64](https://github.com/Troyevv/Marvin/releases)** · [Installation](#install-marvin) · [Connect ChatGPT](#connect-chatgpt) · [EDGPT](#fly-with-edgpt) · [Release status](#release-status)

[![English setup wizard on Windows in the MARVIN theme](docs/integration/language/marvin-en-1920.png)](docs/integration/language/marvin-en-1920.png)

The screenshot shows the English localization branch. [Compare both languages and themes at two sizes](docs/integration/language/README.md).

## Install Marvin

Marvin Desktop runs on Windows 10 or 11 x64. Screen capture requires Windows 10 version 2004 or later. Python and Qt are included. Updates and external services require internet access. Local EDGPT needs access to your Elite Dangerous journals.

1. Open [Releases](https://github.com/Troyevv/Marvin/releases). Download the Windows x64 file ending in **Setup.exe** for per-user installation and automatic update checks. For a portable copy, extract the **entire Windows x64 ZIP** to a writable directory and open **Marvin.exe**. The source code archives contain no ready-to-run Windows application.
2. In builds containing [#234](https://github.com/Troyevv/Marvin/issues/234), select **English** or **Русский** on the welcome page. Existing profiles start in Russian. New profiles use Russian for a Russian Windows display language and English otherwise. The installer has its own system-language interface.
3. Choose **Use on this PC** to work locally, or **Connect ChatGPT**. Choose **Continue later** to pause. Return through **Settings → Initial setup** or **Continue setup**. Change the language at the top of **Settings** (Настройки) at any time. Your choice is saved for this profile.
4. Open Marvin from the Windows notification area. Closing Control Center leaves the background service running, including active Journal collection. Choose **Exit application** in the tray menu to stop it.

### What works locally

| Area | What to try |
| --- | --- |
| System | Inspect CPU, memory, storage, network, processes and hardware. Check when a measurement was taken and why a sensor might be unavailable. |
| Files | Select a drive or folder, start an analysis and review large folders, individual files, scan coverage and cleanup candidates. Review the exact plan before deleting anything. |
| Apps and processes | Start a supported app, close it normally, stop a process or uninstall a supported Windows Installer application. Save your work before terminating a process. |
| Desktop | Select a monitor, window or region for a permitted screenshot. External image analysis requires a connected service and permission. |
| EDGPT | Check your ship, route and materials. Find a station, review expedition stops and track exobiology samples. |
| Media | Control a Windows media session, see track notifications and review local listening history. |

## Fly with EDGPT

1. Launch Elite Dangerous once, enter the game and open **Modules → EDGPT** in Marvin. Enable the module if stopped. Under the same Windows account, check for recent Journal files in `%USERPROFILE%\Saved Games\Frontier Developments\Elite Dangerous`. If you moved Saved Games, check its current location. Marvin reads game files and maintains a separate archive.
2. Compare the current system and ship with the game. Check the observation time. When the game is closed, the last known reading may still be visible. If the panel is empty, verify a new Journal event appeared and that Marvin can read the folder. Never edit the Journal to force a refresh.
3. Plot a route in the game. The passive **HUD** appears for relevant events such as route changes, jumps and arrival. Try borderless or windowed mode if the overlay is hidden. Press **Ctrl+F10** to open **Command** even when the HUD is hidden. Change a conflicting shortcut in EDGPT settings.
4. In the **Encyclopedia**, look for a station with a **Material Trader**, or check **Outfitting** and **Shipyard**. By default, results depend on previously visited stations. Check the source and age of a listing before departure. Spansh is optional and sends search parameters to an external API. Allow Command and MCP separately as needed.
5. Confirm a station as a temporary target only if you want Marvin to replace the clipboard with its system name. Plot the route yourself in the Galaxy Map. Check the HUD on arrival and at docking. A favorite survives a restart. Active guidance ends with the game session.
6. Open **Research** to compare FSS and DSS observations, review biological signals and track samples collected with the Genetic Sampler. Value estimates from EDEXO are provisional. Check actual sales at Vista Genomics.

## Connect ChatGPT

You need a ChatGPT workspace that allows a private custom MCP plugin and an OpenAI organization that permits Secure MCP Tunnel. Creating a tunnel requires Tunnels **Read** and **Manage**. Running the client requires **Read** and **Use**. Check [account and workspace availability](https://help.openai.com/en/articles/12584461) before creating credentials. Your administrator may need to enable custom plugins or create one for you.

1. In the wizard, select **Connect ChatGPT**. In [ChatGPT Plugins](https://chatgpt.com/plugins), check that **+ → Add custom MCP server** is available in the intended workspace.
2. In [OpenAI Tunnels](https://platform.openai.com/settings/organization/tunnels), create a tunnel named Marvin, allow the intended workspace and copy the complete tunnel ID. Use your existing tunnel if it is dedicated to this PC.
3. In [API keys](https://platform.openai.com/settings/organization/api-keys), choose the correct organization and project. Create a restricted secret key with the required tunnel permissions. Follow the [official permissions guide](https://github.com/openai/tunnel-client/blob/master/docs/permissions.md). Enter the ID and secret in the local wizard. Never paste a key into a chat, screenshot or issue.
4. Select the connection route and run the check. If it fails, check the ID, key permissions, network and proxy. A configured proxy failure does not authorize switching to a direct connection. Keep the MCP port on loopback.
5. Choose **Add plugin**. In ChatGPT, add a custom MCP server named Marvin. Select **Tunnel**, your tunnel and **No authentication** for this tunnel connection. Review the warning and create the private plugin. Find `marvin_get_status` in its tools and install the plugin. If the tunnel is absent, check workspace access. Refresh the tool list after an upgrade.
6. In Marvin, choose **Plugin installed → Allow reading for session**. In a new chat select **@Marvin** and ask “Use marvin_get_status to check this PC and list the running modules.” Confirm that the wizard records the request. A green tunnel indicator alone does not verify a ChatGPT call.
7. In **Settings → Access → EDGPT**, allow the relevant game data reads. Ask “Which system did I last visit, which ship was I flying and how recent is the observation?” Compare the answer with Command. Leave target and clipboard control off unless you need it.

Dot can deliver answers, briefings and significant event reports to the desktop. Set up each recipient and grant only the sources you want to share. Codex uses a separate client, sign-in and project folder. Review the exact file excerpt before authorizing external processing.

## Data and access

MCP permissions start closed. Review permissions on the PC that executes the action. Pause a module or revoke access in Settings. Review commands, paths, timeouts and expected effects before agreeing. A ten-minute session for standard commands requires a compatible client. End it from Marvin. Elevated commands still require separate confirmation and Windows UAC. Elevated NTFS snapshots are local to their session and are released on close.

Installed Desktop uses `%LOCALAPPDATA%\Marvin\installed\user`. The default portable profile is `%LOCALAPPDATA%\Marvin\user`. Settings, module databases, audit records, the EDGPT archive and Media history belong to the profile. Saved tunnel keys use Windows DPAPI. An authorized MCP result may include command output, a screenshot or file contents. External replies, user files and original diagnostics keep their source language.

[Updates, recovery, PR Testing, Media and Server](docs/integration/language/operations.en.md) · [Contributing translations](docs/integration/language/contributing.md) · [Development](DEVELOPMENT.md)

## Release status

As of 14 December 2026, [Stable v0.1.123](https://github.com/Troyevv/Marvin/releases/tag/v0.1.123) is the latest stable Windows release. The latest preview is [v0.1.0-preview.120](https://github.com/Troyevv/Marvin/releases/tag/v0.1.0-preview.120). The English UI in this branch requires the [PR build](https://github.com/Troyevv/Marvin/pull/235) or a subsequent release containing it.

- Both releases include Desktop, System, approved commands, ChatGPT, Dot, Codex, Media, updates, EDGPT HUD and Command, search and atlas E1–E4 and exobiology X1–X3. In-game sampling and expedition acceptance remains open.
- Server is experimental and built separately for Debian 13 amd64. Multi-PC connections, Linux diagnostics and n8n have test deployments. Physical device acceptance and all Dot channels remain open. See [Server status](docs/integration/Marvin-Server/acceptance-218/README.md).
- Additional Galaxy Search and Galaxy Knowledge features, more species photos, independent Server initiative and mobile controls are on the [roadmap](ROADMAP.md). [Report a problem](https://github.com/Troyevv/Marvin/issues).

## License and credits

Marvin code is available under the [MIT license](LICENSE). Third-party data and artwork retain their respective terms. Thanks to [Marvin contributors](https://github.com/Troyevv/Marvin/graphs/contributors), testers, [PanosFilGit and EDGPT contributors](https://github.com/PanosFilGit/EDGPT), EDCD/EDDI, EDEXO, Spansh, ED Astrometrics, Galactic Exploration Catalog photographers, Elite Dangerous Almanac, SpyTec and Frontier Developments.

[EDGPT license](docs/integration/EDGPT-LICENSE.txt) · [EDDI license](src/marvin/edgpt/locales/LICENSE-EDDI.md) · [EDEXO notice](src/marvin/edgpt/edexo/NOTICE.md) · [Photos](src/marvin/edgpt/edexo/PHOTOS.md) · [Ships](src/marvin/ui/qml/ships/README.md) · [Rank badges](src/marvin/ui/qml/ranks/README.md)

> Marvin was created using assets and imagery from Elite Dangerous, with the permission of Frontier Developments plc, for non-commercial purposes. It is not endorsed by nor reflects the views or opinions of Frontier Developments and no employee of Frontier Developments was involved in the making of it.
