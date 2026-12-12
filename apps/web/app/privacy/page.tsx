import type { Metadata } from "next";
import { LegalPage } from "@/components/legal-page";

export const metadata: Metadata = { title: "Privacy Policy · HypeUp" };

export default function Privacy() {
  return <LegalPage title="Privacy Policy" updated="12 December 2026">
    <h2>What we collect</h2>
    <ul>
      <li><strong>Account:</strong> your name and email, through our sign-in provider Clerk.</li>
      <li><strong>Your activity:</strong> events, offers, videos and captions you send, and the results of the video checks.</li>
      <li><strong>If you connect TikTok</strong> (optional): your TikTok username, display name, profile picture, follower, like and video counts, and the view, like and comment counts of your public videos. We never see your TikTok password. If you allow it, HypeUp can send a video you choose to your TikTok inbox as a draft; you finish and post it in TikTok. HypeUp cannot post publicly, delete anything or send messages for you.</li>
      <li><strong>If you connect YouTube</strong> (optional): your channel’s name, handle, picture, and subscriber, view and video counts. If you allow uploads, HypeUp uploads only the videos you choose, as private; you decide in YouTube Studio whether to publish them. HypeUp cannot edit or delete anything on your channel. YouTube data is used under the <a href="https://www.youtube.com/t/terms">YouTube Terms of Service</a> and the <a href="https://policies.google.com/privacy">Google Privacy Policy</a>.</li>
    </ul>
    <h2>Why</h2>
    <p>To run HypeUp: show brands your public reach (brands see a “Verified” badge with the handle and follower or subscriber count of each account you connect), check that a video you send for an event meets its rules (for example a minimum number of views), and show you the results.</p>
    <h2>What we don’t do</h2>
    <p>We don’t sell your data, don’t use it for advertising, and don’t use TikTok data to train AI models. Videos are analysed by automated tools only to check them against an event’s rules.</p>
    <h2>Where it is stored and for how long</h2>
    <p>On HypeUp’s servers (Railway) and with the services that run sign-in (Clerk) and video analysis. TikTok and YouTube access is kept until you disconnect or delete your account; disconnecting deletes the stored access and the badge immediately. Test data may be reset at any time.</p>
    <h2>Your choices</h2>
    <p>Disconnect TikTok or YouTube from your HypeUp page, in your TikTok settings, or at <a href="https://myaccount.google.com/permissions">Google’s third-party access page</a>. To see or delete your data, open an issue at <a href="https://github.com/tripondavid/hypeup/issues">github.com/tripondavid/hypeup</a> and we will handle it.</p>
  </LegalPage>;
}
