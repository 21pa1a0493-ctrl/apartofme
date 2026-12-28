FROM python:3.12-slim
WORKDIR /app
COPY server.py .
RUN useradd --system --no-create-home companion
USER companion
ENV PORT=10000 PYTHONUNBUFFERED=1
EXPOSE 10000
CMD ["python", "-u", "server.py"]
