from flask import Flask, request, jsonify
from datetime import datetime, timezone
import json

app = Flask(__name__)

@app.route('/generate-plan', methods=['POST'])
def generate_plan():
    data = request.get_json()
    study_hours = data.get('study_hours')

    # Mock plan generation
    plan = {
        "date": datetime.now(timezone('Asia/Kolkata')).isoformat(),
        "subject": "Math",
        "unit": "Algebra",
        "hours": study_hours,
        "reason": "Practice problems"
    }

    return jsonify(plan)

if __name__ == '__main__':
    app.run(debug=True)
