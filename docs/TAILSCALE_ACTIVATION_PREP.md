# Tailscale activation preparation

Reference rollout: the Pi and a phone were enrolled, the separate mobile
listener and tailnet-only Serve were enabled, the 443-only grant passed policy
tests, and the phone loaded the dashboard over cellular. Funnel remained off.
Cross-device conversation continuation has since been exercised between phone,
laptop and desktop. Device revocation remains an installation acceptance test.
The existing home-LAN dashboard is a separate administrative surface.
See [the security model](REMOTE_ACCESS_SECURITY.md) for the trust boundaries;
keep this installation's actual names and addresses in private operations notes.

For another installation, use the [per-user Gateway profile](DESKTOP_ACCESS.md).

## Portable desktop activation

Use this sequence for a new standalone or integrated desktop Gateway:

1. Install and sign in to Tailscale locally. Approve the desktop and record its
   exact MagicDNS `*.ts.net` name and the operator's exact Tailscale login. Do
   not enable Funnel, subnet routes, exit-node advertising or Tailscale SSH.
2. Create and check the Gateway profile. Keep its generated backend and mobile
   proxy keys private and unique to this installation. Set `[mobile].enabled`,
   the exact host/login and the operator permission list. The generated profile
   enables the routine operator surface; reduce it only for a different threat model.
3. Start `profile dashboard` and `profile mobile`. Confirm both listeners are
   loopback-only and that an unauthenticated request to the backend is denied.
4. Run `tailscale serve --bg http://127.0.0.1:18844`, substituting the profile's
   operator port, then inspect `tailscale serve status`. Never Serve the
   backend port. Open the reported HTTPS URL at `/mobile/`.
5. Review the complete tailnet policy. Grant only the intended operator/device
   path to this machine on TCP 443. A narrow new grant is ineffective if an
   older allow-all ACL or grant still applies.
6. Test the approved browser, a second identity, direct backend and SSH ports,
   a disabled Gateway permission, Wi-Fi-to-cellular continuity and removal of
   the test device. Confirm another Gateway in the tailnet is unchanged.

Rollback is to remove this machine's Serve mapping or 443 grant first, then stop
the operator front-door process. This does not require deleting its conversation store
or changing another Gateway.

The remaining deployment notes below describe the existing Pi's additional
firewall, LAN-certificate and isolated-rig boundaries. They are reference
evidence, not prerequisites for a standalone desktop.

## Prepared state

- Tailscale is installed on the Pi; `tailscaled` is running for enrollment.
- The Pi host firewall drops inbound traffic outside explicit LAN and private-rig
  allowances. Its forwarding policy drops transit except the existing narrow
  `eth0` to `wlan0` rig flow and established return traffic. There is no
  `tailscale0` allowance yet. Outbound connections remain available.
- Pi SSH uses keys only and disables root login and agent/X11 forwarding. The
  eth0 ingress rule admits SSH (TCP/22) and NFSv4 (TCP/2049) from the isolated
  rig and worker subnet. The NFS export admits that
  subnet. Wi-Fi and Tailscale do not admit NFS; Tailscale has no inbound grant.
- The separate mobile front door is implemented. Tailscale enrollment alone
  must not publish the existing broad LAN dashboard.

## Before enrolling the Pi

1. Inspect the existing tailnet policy and devices in the admin console. Save a
   private backup of that policy. Do not overwrite an active tailnet's grants
   with the example file: doing so may interrupt other devices.
2. Remove any default or legacy allow-all ACL that would override narrow grants.
   Start with a policy that grants the Pi no inbound access. Check the admin
   console's policy tests, including denial from an unapproved user and denial
   of Pi SSH, manager, gateway API, NFS, and rig routes. The example
   `deploy/tailscale-policy.hujson.template` shows the later 443-only session
   grant; do not apply it until the session front door exists.
3. Decide the operator identity and Pi tag/device ownership, then configure
   device approval and key-expiry policy. Record real account, device, and
   recovery details in the private operations store, not this repository.
4. Confirm a working local SSH path and an operator rollback path. Verify
   `pi-host-ingress.service`, the gateway, and the rig NFS mount are healthy.

## First enrollment and network check

1. Enroll only the Pi with the restrictive policy. Keep Serve, Funnel, subnet
   routes, and exit-node advertising off. Preserve the existing IPv4 forwarding
   for the isolated rig network; never add a `tailscale0` forwarding allowance.
   Do not expose the rig.
2. Confirm tailnet membership and outbound coordination. Check the Pi's
   `tailscale0` interface and effective host firewall rules. From another
   tailnet device, prove inbound attempts are denied. From the LAN, prove SSH
   and client-certificate dashboard access still work; from the rig, prove
   key-only SSH and NFS still work. Check `nft` and Tailscale logs for
   unintended drops.
3. Only when the separate authenticated mobile listener exists, merge
   a 443-only operator grant with explicit denial tests. Configure Serve for
   that loopback listener, never for the administrative dashboard. With the
   host firewall active, test access from an approved and an unapproved device;
   add a narrowly scoped `tailscale0` ingress rule only if the measured Serve
   path requires it. Keep forwarding drop and do not permit NFS or manager ports.
4. Verify session authentication, authorization, origin/CSRF defenses, and
   revocation before relying on phone access. A tailnet identity is a network
   gate, not the application's action authorization.

The first networking session can finish at denied-by-default enrollment. A
working remote chat session also needs the separate mobile front door and
its application security checks.

References: [Tailscale policy syntax](https://tailscale.com/docs/reference/syntax/policy-file),
[grants](https://tailscale.com/docs/reference/syntax/grants),
[access control](https://tailscale.com/docs/features/access-control/acls),
[Serve](https://tailscale.com/docs/features/tailscale-serve), and
[firewall ports](https://tailscale.com/docs/reference/faq/firewall-ports).
