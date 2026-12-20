FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PATH="/app/.venv/bin:$PATH" \
    WAREHOUSE=databricks
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --extra databricks
COPY powercast ./powercast
COPY app.py ./
COPY .streamlit ./.streamlit
COPY reports ./reports
EXPOSE 8501
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8501/_stcore/health')"
CMD ["streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0", "--server.headless=true"]
