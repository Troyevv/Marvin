@echo off
setlocal
echo Marvin Server - private HTTPS via administrative SSH
powershell.exe -NoProfile -Command "$target = Read-Host 'SSH user@host'; if ($target -notmatch '^[a-zA-Z0-9_][a-zA-Z0-9_.-]*@[a-zA-Z0-9][a-zA-Z0-9.-]*$') {exit 1}; ssh.exe -N -o ExitOnForwardFailure=yes -L 127.0.0.1:18445:127.0.0.1:18445 -L 127.0.0.1:18444:127.0.0.1:18444 -L 127.0.0.1:19443:127.0.0.1:19443 -L 127.0.0.1:18443:127.0.0.1:18443 $target"
