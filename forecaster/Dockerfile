# Build from the repo root, after training:
#   docker build -f forecaster/Dockerfile -t localhost:5001/forecaster:0.1 .
FROM python:3.12-slim

RUN pip install --no-cache-dir \
      prometheus-client==0.27.0 requests==2.34.2 pandas==3.0.5 numpy==2.5.5 \
      scikit-learn==1.9.1 joblib==1.6.0 pyyaml==6.0.3

WORKDIR /app
COPY m4/__init__.py m4/extract.py m4/
COPY m5/__init__.py m5/features.py m5/capacity.py m5/
COPY models/demand_h15.joblib models/demand_h30.joblib models/demand_h60.joblib models/
COPY forecaster/forecaster.py .

ENV CAPACITY_YAML=/config/capacity.yaml
USER 65534
EXPOSE 8000
CMD ["python", "-u", "forecaster.py"]
