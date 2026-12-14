FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
CMD ["sh","-c","python manage.py migrate --run-syncdb && uvicorn server:application --host 0.0.0.0 --port 8000"]
