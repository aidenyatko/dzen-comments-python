FROM node:22-bookworm AS web
WORKDIR /web
RUN npm install --no-audit --no-fund react@19.2.3 react-dom@19.2.3 esbuild@0.27.2
COPY client.jsx .
RUN ./node_modules/.bin/esbuild client.jsx --bundle --minify --outfile=bundle.js

FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
COPY --from=web /web/bundle.js public/bundle.js
CMD ["sh","-c","python manage.py migrate --run-syncdb && exec uvicorn server:application --no-proxy-headers --no-access-log --host 0.0.0.0 --port 8000"]
