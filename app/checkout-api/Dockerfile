FROM python:3.12-slim

RUN pip install --no-cache-dir prometheus-client==0.27.0

WORKDIR /app
COPY app.py .

USER 65534
EXPOSE 8080
CMD ["python", "-u", "app.py"]
