FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir ".[postgis]"
COPY data ./data
ENV NILEGEO_DATA=/app/data
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health')" || exit 1
USER nobody
CMD ["uvicorn", "nilegeo.api:app_factory", "--factory", "--host", "0.0.0.0", "--port", "8000"]
