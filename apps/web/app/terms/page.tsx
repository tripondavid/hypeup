import type { Metadata } from "next";
import { LegalPage } from "@/components/legal-page";

export const metadata: Metadata = { title: "Terms of Service · HypeUp" };

export default function Terms() {
  return <LegalPage title="Terms of Service" updated="12 December 2026">
    <h2>What HypeUp is</h2>
    <p>HypeUp is a test version of a marketplace where brands run events and creators send videos that are checked against the brand’s rules. It is a hackathon prototype, offered as is, without any guarantee that it works or stays available.</p>
    <h2>No real money</h2>
    <p>Budgets, payouts, fees and wallets in HypeUp are simulated. No real payment is made, held or owed by anyone.</p>
    <h2>Your account and content</h2>
    <p>Use HypeUp only with accounts and videos you are allowed to use. You keep the rights to what you upload; you let HypeUp store and process it only to run the features you use, such as checking a video or cutting clips.</p>
    <h2>Connected TikTok accounts</h2>
    <p>Connecting TikTok is optional. You can disconnect at any time in HypeUp, and remove HypeUp’s access in your TikTok settings. Your use of TikTok remains subject to TikTok’s own terms.</p>
    <h2>Ending</h2>
    <p>We may reset test data or shut the prototype down at any time. These terms may change while HypeUp is in testing; the date above shows the latest version.</p>
    <h2>Contact</h2>
    <p>Questions: open an issue at <a href="https://github.com/tripondavid/hypeup/issues">github.com/tripondavid/hypeup</a>.</p>
  </LegalPage>;
}
