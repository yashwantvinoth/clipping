# Connect YouTube (free)

You create your own free "developer app" with Google so ZofaxClipping can upload Shorts and read
stats for your channel. It takes about 10 minutes.

1. Go to <https://console.cloud.google.com/> and create a new project (e.g. "ZofaxClipping").
2. Use the search bar to find **YouTube Data API v3** and click **Enable**. Do the same for
   **YouTube Analytics API** (it gives exact watch hours and Shorts views on the Monetization page).
3. **APIs & Services → OAuth consent screen** (Google Auth Platform):
   - User type: **External**. App name: ZofaxClipping. Add your email.
   - **Audience → Test users**: add the Google account that owns your channel.
   - Then click **Publish app** (moves it to "In production"). Without this, Google
     signs you out every 7 days. You'll see an "unverified app" warning when linking.
     Click *Advanced → Go to ZofaxClipping*. That's normal for a personal app.
4. **APIs & Services → Credentials → Create credentials → OAuth client ID**:
   - Application type: **Web application**
   - **Authorized redirect URIs**: paste the address shown in ZofaxClipping
     (Accounts → YouTube → Set up), e.g. `https://my-pc.tail1234.ts.net/api/oauth/youtube/callback`.
     If you haven't set up phone access, use `http://localhost:8000/api/oauth/youtube/callback`.
5. Copy the **Client ID** and **Client secret** into ZofaxClipping (Accounts → YouTube → Set up) and save.
6. Click **Link account**, sign in, and allow access.

## Things to know

- **Uploads start private.** Google makes uploads from new developer apps private until
  the app passes a free audit. You can switch each one to public in YouTube Studio.
  To lift this, fill in the YouTube API Services audit form:
  <https://support.google.com/youtube/contact/yt_api_form>. Approval usually takes a few weeks.
- **Daily limit:** the free quota allows about 6 uploads a day per Google project. ZofaxClipping's
  default YouTube daily cap is 5 (Settings → Posting schedule).
