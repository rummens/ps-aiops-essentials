#   docker build -t localhost:5001/scaler:0.1 scaler/
FROM python:3.12-slim

RUN pip install --no-cache-dir flask==3.1.3 kubernetes==37.0.3 prometheus-client==0.27.0

WORKDIR /app
COPY receiver.py .

USER 65534
EXPOSE 8080
CMD ["python", "-u", "receiver.py"]
