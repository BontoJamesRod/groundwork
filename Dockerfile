FROM node:22-slim AS web
WORKDIR /web
COPY web/package*.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir -e .
COPY reports ./reports
COPY --from=web /web/dist ./web/dist
RUN useradd --system app
USER app
EXPOSE 8000
CMD ["groundwork", "serve", "--host", "0.0.0.0"]
