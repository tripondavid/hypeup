import type { Metadata } from "next";
import { LegalPage } from "@/components/legal-page";

export const metadata: Metadata = { title: "Privacy Policy · HypeUp" };

export default function Privacy() {
  return <LegalPage title="Privacy Policy" updated="12 December 2026">
    <h2>What we collect</h2>
    <ul>
      <li><strong>Account:</strong> your name and email, through our sign-in provider Clerk.</li>
      <li><strong>Your activity:</strong> events, offers, videos and captions you send, and the results of the video checks.</li>
      <li><strong>If you connect TikTok</strong> (optional): your TikTok username, display name, profile picture, follower, like and video counts, and the view, like and comment counts of your public videos. We never see your TikTok password and cannot post, delete or send messages for you.</li>
    </ul>
    <h2>Why</h2>
    <p>To run HypeUp: show brands your public reach, check that a video you send for an event meets its rules (for example a minimum number of views), and show you the results.</p>
    <h2>What we don’t do</h2>
    <p>We don’t sell your data, don’t use it for advertising, and don’t use TikTok data to train AI models. Videos are analysed by automated tools only to check them against an event’s rules.</p>
    <h2>Where it is stored and for how long</h2>
    <p>On HypeUp’s servers (Railway) and with the services that run sign-in (Clerk) and video analysis. TikTok access is kept until you disconnect or delete your account; disconnecting deletes the stored TikTok access immediately. Test data may be reset at any time.</p>
    <h2>Your choices</h2>
    <p>Disconnect TikTok from your HypeUp page or in your TikTok settings. To see or delete your data, open an issue at <a href="https://github.com/tripondavid/hypeup/issues">github.com/tripondavid/hypeup</a> and we will handle it.</p>
  </LegalPage>;
}
