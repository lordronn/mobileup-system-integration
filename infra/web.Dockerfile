FROM node:22-bookworm AS dependencies
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-fund --no-audit

FROM dependencies AS source
COPY frontend/ ./

FROM source AS validation
RUN npm run typecheck && npm test && npm run build

FROM source AS build
RUN npm run build

FROM nginx:stable-alpine
COPY infra/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist/ /usr/share/nginx/html/
