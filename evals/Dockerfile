FROM python:3.12-slim

# A suíte só usa a biblioteca padrão: não há dependências a instalar.
WORKDIR /srv
COPY . ./evals
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

RUN useradd --uid 10002 --no-create-home suite
USER suite

CMD ["python", "-m", "evals.run"]
