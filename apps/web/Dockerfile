# Web image (F0-02, extended in F0-03).
#
# Build context is the REPOSITORY ROOT, not apps/web, because the application consumes generated types
# from packages/contracts through a tsconfig path mapping. A build context of apps/web cannot see
# those files at all, and the build fails with "Cannot find module '@rsvp/contracts'".
#
# The source tree is laid out inside the image exactly as it is in the repository, so the relative
# path mapping resolves identically in both places. Mirroring the layout is deliberate: a different
# layout would make the mapping depend on an arithmetic coincidence that breaks silently.
#
# Three stages: install from the committed lockfile, build, then run the standalone output.

FROM node:22-alpine AS deps
WORKDIR /repo/apps/web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci

FROM node:22-alpine AS builder
WORKDIR /repo/apps/web
ENV NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /repo/apps/web/node_modules ./node_modules
COPY apps/web/ ./
COPY packages/contracts/ /repo/packages/contracts/
# The RSVP timing engine is a source-only workspace package (F3-02): copy it like the contracts.
COPY packages/rsvp-engine/ /repo/packages/rsvp-engine/
RUN npm run build

FROM node:22-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0

RUN addgroup --system --gid 10001 nodejs \
 && adduser --system --uid 10001 --ingroup nodejs nextjs

COPY --from=builder --chown=nextjs:nodejs /repo/apps/web/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /repo/apps/web/.next/static ./.next/static
COPY --from=builder --chown=nextjs:nodejs /repo/apps/web/public ./public

USER nextjs

EXPOSE 3000

CMD ["node", "server.js"]
