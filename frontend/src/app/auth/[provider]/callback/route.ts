import { NextRequest, NextResponse } from "next/server";

const ALLOWED_PROVIDERS = new Set(["google", "meta"]);
const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000"
).replace(/\/$/, "");

export async function GET(
  request: NextRequest,
  context: { params: Promise<{ provider: string }> },
) {
  const { provider } = await context.params;
  if (!ALLOWED_PROVIDERS.has(provider)) {
    return NextResponse.json(
      { detail: "Unsupported OAuth provider" },
      { status: 404 },
    );
  }

  const target = new URL(
    `/auth/${provider}/callback${request.nextUrl.search}`,
    API_BASE_URL,
  );
  return NextResponse.redirect(target, 307);
}
