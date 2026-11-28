FROM python:3.12-slim
WORKDIR /app
COPY server.py bookkeeping.py ./
COPY static ./static
ENV VACCOUNTING_HOST=0.0.0.0 VACCOUNTING_PORT=8000 VACCOUNTING_DB=/data/vaccounting.db
VOLUME /data
EXPOSE 8000
CMD ["python", "server.py"]
