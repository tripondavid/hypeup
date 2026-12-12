// No route lists an influencer's own submissions yet, so this browser remembers the ones it sent.
const key = (userId: string) => `hypeup-sent-${userId}`;
export function sentVideos(userId: string, offerId?: string): string[] {
  try { return JSON.parse(localStorage.getItem(offerId ? `${key(userId)}:offer:${offerId}` : key(userId)) ?? "[]"); } catch { return []; }
}
export function rememberVideo(userId: string, id: string, offerId?: string) {
  if (offerId) localStorage.setItem(`${key(userId)}:offer:${offerId}`, JSON.stringify([id, ...sentVideos(userId, offerId)].slice(0, 50)));
  localStorage.setItem(key(userId), JSON.stringify([id, ...sentVideos(userId)].slice(0, 50)));
}
