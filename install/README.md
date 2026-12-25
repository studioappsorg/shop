# Installing Shop

On a fresh Ubuntu or Debian server (a $5–6 a month VPS is plenty), with a domain or subdomain
(for example `shop.yourbusiness.com`) whose A record points at the server:

```sh
curl -fsSL https://getstudioapps.com/shop | sudo bash
```

It asks for the address, then installs Docker and the server's shared Caddy (the `studioapps`
command, from [studio-edge](https://github.com/studioappsorg/studio-edge)), which holds ports 80
and 443 and gets and renews each Studio app's HTTPS certificate. Shop runs behind it, in
`/opt/studioapps/shop`, so other Studio apps can share the server. It also adds a `shop`
command and a daily backup. Open the address: the first person to set it up becomes its
administrator and the owner of its first account.

Run it again any time to change the address or repair an install; your data is kept.

To run Shop with the other Studio apps behind one sign-in, install
[StudioHub](https://getstudioapps.com/hub) instead and add Shop from Account > Apps.

## The `shop` command

```
shop status                     Is it running? And what the shared Caddy serves
shop logs [app|caddy|access]    Follow the app's log, the shared Caddy's, or the access log
shop update                     Get the latest version (backs up first)
shop backup                     Back up every account now (daily backups keep two weeks)
shop restore FILE               Put a backup back
shop restart                    After editing .env
shop reset-password EMAIL       For someone who's locked out
shop accounts                   List the accounts on this install
shop create-api-key NAME [ACCOUNT]
                                   An API key, e.g. for an app that delivers reports
shop uninstall                  Stop it and take its site off the shared Caddy (data kept)
```

The shared Caddy has its own command: `studioapps sites`, `studioapps edge status`.

Owners can also download a backup of their own account, or restore one, in Settings → Backups.

## Options

`--domain`, `--email` (for the certificate), `--dir` (default `/opt/studioapps/shop`),
`--image`, `--edge-script FILE` (the shared Caddy's script from a file), `--caddy-extra TEXT`
(extra lines for Shop's site), `--yes` (no questions), `--skip-dns-check`, `--dry-run`
(write the files only).

## Testing the installer

`install/server-test.sh` runs the real installer against Docker and the shared Caddy on a
throwaway machine (it takes over ports 80 and 443): a fresh install, setting it up, backup and
restore, running it again, sharing the server with another app, uninstalling, and something
else holding port 443. CI runs it on every pull request.

```sh
docker build -f server/Dockerfile -t shop-test .
sudo install/server-test.sh --image shop-test --i-understand
```
