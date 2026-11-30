# Connect TikTok (free)

1. Finish [phone access](SETUP-PHONE.md) first. TikTok only accepts **https** sign-in addresses.
2. Go to <https://developers.tiktok.com/>, log in, **Manage apps → Connect an app**.
3. Fill in the basics (name, icon, category). For terms and privacy URLs you can use your
   public ZofaxClipping address.
4. **Add products**: **Login Kit** and **Content Posting API**. In Content Posting API,
   turn on **Direct Post**.
5. **Scopes**: `user.info.basic`, `user.info.stats`, `video.publish`, `video.upload`, `video.list`.
6. **Login Kit → Redirect URI**: paste the address from ZofaxClipping (Accounts → TikTok → Set up),
   e.g. `https://my-pc.tail1234.ts.net/api/oauth/tiktok/callback`.
7. Under **Sandbox**, add your TikTok account as a target user (so you can test before review).
8. Copy the **Client key** and **Client secret** into ZofaxClipping and save, then **Link account**.

## Things to know

- **Until TikTok reviews your app, posts are "Only me" (private).** You can make each one
  public in the TikTok app. Or switch the account to **Drafts** in ZofaxClipping
  (Accounts → TikTok → Drafts): clips land in your TikTok inbox and you post them with one tap.
- To post publicly automatically, submit the app for review in the developer portal.
  TikTok wants a short screen recording of the posting flow (ZofaxClipping's Review screen works).
