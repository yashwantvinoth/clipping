# Connect Instagram (free)

Works for your own account straight away. No Meta review is needed while the app is in
development mode and you're a tester.

1. Finish [phone access](SETUP-PHONE.md) first. Meta only accepts **https** addresses.
2. In the Instagram app: **Settings → Account type and tools → Switch to professional account**
   (Creator or Business).
3. Go to <https://developers.facebook.com/apps/> → **Create app** → use case **Other** →
   type **Business**.
4. On the app dashboard, add the **Instagram** product → **API setup with Instagram login**.
5. **Generate access tokens → Add account**: add your Instagram account as an **Instagram tester**,
   then accept the invite in Instagram (Settings → Website permissions → Apps and websites → Tester invites).
6. **Set up Instagram business login → Business login settings → OAuth redirect URIs**:
   paste the address from ZofaxClipping (Accounts → Instagram → Set up),
   e.g. `https://my-pc.tail1234.ts.net/api/oauth/instagram/callback`.
7. Copy the **Instagram app ID** and **Instagram app secret** (shown on the Instagram API
   setup page, *not* the Facebook App ID) into ZofaxClipping, save, then **Link account**.

## Things to know

- Instagram allows up to 50 API posts per account per day.
- Access lasts 60 days and ZofaxClipping renews it automatically while it's running. If the PC is off
  for 2 months, you'll need to re-link.
