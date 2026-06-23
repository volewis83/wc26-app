#!/bin/bash
# Startup script for World Cup Bracket App

# Make sure we are in the correct directory
cd "$(dirname "$0")"

echo "Setting up Python environment..."
# Create a virtual environment
/usr/bin/python3 -m venv venv

# Activate the virtual environment
source venv/bin/activate

# Install dependencies
echo "Installing dependencies..."
pip install -r requirements.txt

# Start the server
echo "Starting FastAPI server on http://localhost:8000"
uvicorn main:app --reload
