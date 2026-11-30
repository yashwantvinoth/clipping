# Use ZofaxClipping on your iPhone

ZofaxClipping runs on your Windows PC. Your iPhone opens it as a home-screen app over a secure
(https) address, so it works on mobile data too, not just home Wi‑Fi.

## 1. Set a password

In ZofaxClipping on your PC: **Settings → Password**. Pick something strong; anyone with your
address and password can control your accounts.

## 2. Give your PC a secure address (free, permanent): Tailscale Funnel

1. Install Tailscale on the PC: <https://tailscale.com/download/windows> and sign in
   (a free personal account is fine).
2. In the Tailscale admin console, turn on **HTTPS certificates** and **Funnel**
   (DNS page → Enable HTTPS; Access controls → allow funnel. The first time you run the
   command below it prints a link that does this for you).
3. Open **Command Prompt** and run:

   ```
   tailscale funnel --bg 8000
   ```

   It prints an address like `https://my-pc.tail1234.ts.net`. It stays the same, even after restarts.
4. In ZofaxClipping: **Settings → Phone access**, paste that address and **Save changes**.

> Why not a random tunnel link? TikTok and Instagram need you to register your
> sign-in address in advance, so it must never change. Tailscale's doesn't.

## 3. Add it to your home screen

1. On your iPhone, open the address in **Safari**.
2. Enter your password.
3. Tap **Share** (square with an arrow) → **Add to Home Screen** → **Add**.

ZofaxClipping now opens full-screen like any other app, with Home, Review, Channels and Stats at
the bottom.

## Keep the PC ready

- Leave the PC on. ZofaxClipping keeps it from sleeping while automation is on, but it can't
  work if the PC is shut down.
- Closing the ZofaxClipping window keeps it running in the tray (near the clock).
  Right-click the tray icon → **Quit ZofaxClipping** to stop it fully.
- The installer can set ZofaxClipping to start with Windows (also in **Settings → Windows**).
