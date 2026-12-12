// Clerk (fork): only when the server has the secret key; otherwise every request passes straight through.
import { NextResponse } from "next/server";
import { clerkMiddleware } from "@clerk/nextjs/server";

export default process.env.CLERK_SECRET_KEY ? clerkMiddleware() : () => NextResponse.next();

export const config = {
  matcher: ["/((?!_next|[^?]*\\.(?:html?|css|js(?!on)|jpe?g|webp|png|gif|svg|ttf|woff2?|ico|csv|docx?|xlsx?|zip|webmanifest|mp4)).*)", "/(api|trpc)(.*)"],
};
