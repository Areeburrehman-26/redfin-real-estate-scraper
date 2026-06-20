# 🏠 Redfin Real Estate Scraper

![Preview](preview.png)

A full-stack real estate data scraper with a **Flask web UI**, **Selenium** backend, and an async **job queue** system. Scrapes Redfin property listings including price, beds, baths, sqft, and address.

## Features

- **Flask Web Interface** — Search any location and trigger scrapes from the browser
- **Async Job Queue** — Selenium runs in a background thread; jobs are queued and processed one at a time
- **Live Job Status** — Poll job progress and retrieve results via REST API
- **Structured Output** — Returns clean JSON with all listing details
- **CORS Enabled** — Ready to connect to any frontend

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend | Python, Flask, Flask-CORS |
| Scraper | Selenium, ChromeDriver |
| Architecture | Background thread + job queue |

## Quick Start

```bash
pip install -r requirements.txt
python app.py
```

Then open `http://localhost:5000` in your browser.

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/scrape` | Start a new scrape job |
| GET | `/job/<job_id>` | Check job status and get results |
| GET | `/search` | Search location suggestions |

## Project Structure

```
redfin-scraper/
├── app.py          # Flask server + job queue
├── scraper.py      # Selenium scraping logic
├── templates/      # Frontend HTML
└── requirements.txt
