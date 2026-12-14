from glob import escape
import json
from pickletools import string1
from re import S
import string
from unicodedata import name
from urllib import response
from flask import Flask,jsonify
from flask import request
from flask import redirect
from flask import url_for
from mysql.connector import connection,Error,errorcode
from mysql.connector import errorcode
import uuid
import os
from datetime import date, datetime
app = Flask(__name__)

DB_CONFIG = {
    "host": os.environ.get("DB_HOST", "localhost"),
    "user": os.environ.get("DB_USER", "admin"),
    "password": os.environ.get("DB_PASSWORD", "far"),
    "database": os.environ.get("DB_NAME", "Linux"),
}

def get_connection():
    return connection.MySQLConnection(**DB_CONFIG)

@app.errorhandler(Error)
def database_error(exe):
    # The details are logged on the server, not sent to the client.
    app.logger.error("Database error: %s", exe)
    return "Database fejl", 500


@app.get("/")
def health():
    return jsonify({"status": "ok"})



@app.route('/units')
def index():
    cnx = get_connection()
    try:
        cursor = cnx.cursor()
        cursor.execute('SELECT ID FROM `Unites` LIMIT 1')
        fetchdata = cursor.fetchone()
    finally:
        cnx.close()

    if fetchdata is None:
        return 'no data'
    return f'{fetchdata[0]}'

@app.route("/<username>")
def show_user_profile(username):
    return f'User {escape(username)}'

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        response = jsonify({
            "result": 'we',
            "status": 200,
        })
        return response
    return ''

@app.route('/test', methods=['POST'])
def test():
    data = request.get_json(silent=True)
    myuuid = uuid.uuid4()
    return jsonify({"data": data, "uuid": str(myuuid)})

@app.route('/testrun', methods=['POST'])
def testrun():
    data = request.get_json(silent=True) or {}
    testname = data.get("Name")
    if not testname:
        return "fejl: Name mangler", 400

    now = date.today()
    cnx = get_connection()
    try:
        testcursor = cnx.cursor()
        testcursor.execute("INSERT INTO `TestCall` (Name, Time) VALUES (%s, %s)", (testname, now))
        cnx.commit()
    finally:
        cnx.close()

    return f"testrun executed {now} and was a success"

    
@app.route('/DB',methods=['GET','POST'])
def handle_db_request():
    data = request.get_json(silent=True)
    if data is None:
        return "fejl: mangler JSON", 400

    cnx = get_connection()
    try:
        cursor = cnx.cursor()
        if request.method == 'GET':
            result = register_unit(cursor, data)
        else:
            result = save_reading(cursor, data)
        cnx.commit()
        return result
    finally:
        cnx.close()

def register_unit(cursor, data):
    """A new unit registers with a valid, unused start key and gets an ID back."""
    key = data.get('StartKey')
    Name = data.get('Name')
    if not key or not Name:
        return "Fejl i get: StartKey og Name mangler", 400

    status = get_start_key_status(cursor, key)
    if status == "invalid":
        return "Fejl i get: ugyldig StartKey", 400
    if status == "used":
        return "Fejl i get: StartKey er allerede brugt", 409

    # uuid4 is random, uuid1 is built from MAC address and time and can be guessed
    unit_id = str(uuid.uuid4())
    if not claim_start_key(cursor, key, unit_id):
        return "Fejl i get: StartKey er allerede brugt", 409

    create_unit(cursor, unit_id, Name)
    return unit_id, 200

def get_start_key_status(cursor, key):
    """Returns "invalid", "used" or "free" for a start key."""
    cursor.execute("SELECT UsedBy FROM `StartKey` WHERE StartKey = %s", (str(key),))
    row = cursor.fetchone()
    if row is None:
        return "invalid"
    if row[0] is not None:
        return "used"
    return "free"


def get_default_thresholds():
    """The thresholds a new unit starts with: Loudness, Hotness, Humidity."""
    return 40, 25, 50


def claim_start_key(cursor, key, unit_id):
    """Marks the key as used by the unit. Returns False if another unit got there first."""
    # "AND UsedBy IS NULL" makes sure that two devices registering with
    # the same key at the same time can't both succeed.
    cursor.execute(
        "UPDATE `StartKey` SET UsedBy = %s, UsedDate = %s WHERE StartKey = %s AND UsedBy IS NULL",
        (unit_id, date.today(), str(key)))
    return cursor.rowcount == 1

def create_unit(cursor, unit_id, name):
    """Saves the new unit with the default thresholds."""
    loudness, hotness, humidity = get_default_thresholds()
    cursor.execute(
        "INSERT INTO `Unites` (Id, Name, LoudnessThreshold, HotnessThreshold, HumidityThreshold, OprettelseDato) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (unit_id, name, loudness, hotness, humidity, date.today()))

def save_reading(cursor, data):
    """A unit sends a reading, which is checked against the unit's own thresholds."""
    reading = parse_reading(data)
    if reading is None:
        return "fejl i post: Id, Loudness, Hotness og Humidity skal med som tal", 400
    Id, Loudness, Hotness, Humidity = reading

    thresholds = get_thresholds(cursor, Id)
    if thresholds is None:
        return "fejl i post: ukendt Id", 400

    over = is_over_threshold((Loudness, Hotness, Humidity), thresholds)
    table = insert_log(cursor, over, Id, Loudness, Hotness, Humidity)
    return f"Inserted into {table}", 200


def parse_reading(data):
    """Reads Id and the three measurements. Returns None if something is missing or not a number."""
    try:
        return (str(data['Id']), float(data['Loudness']),
                float(data['Hotness']), float(data['Humidity']))
    except (KeyError, TypeError, ValueError):
        return None

def get_thresholds(cursor, unit_id):
    """Fetches the unit's thresholds from the database. Returns None if the unit doesn't exist."""
    cursor.execute(
        "SELECT LoudnessThreshold, HotnessThreshold, HumidityThreshold FROM `Unites` WHERE Id = %s",
        (unit_id,))
    return cursor.fetchone()


def is_over_threshold(values, thresholds):
    """True if any measurement is at or above its threshold."""
    return any(value >= limit for value, limit in zip(values, thresholds))


def insert_log(cursor, over_threshold, unit_id, loudness, hotness, humidity):
    """Saves the reading in ErrorLogs or Logs and returns the table name."""
    # The table name is one of two fixed values, the data itself is passed as parameters
    table = "ErrorLogs" if over_threshold else "Logs"
    cursor.execute(
        f"INSERT INTO `{table}` (Unit, Loudness, Hotness, Humidity, LogDate) VALUES (%s, %s, %s, %s, %s)",
        (unit_id, loudness, hotness, humidity, datetime.now()))
    return table


# Must be at the bottom, after all routes are defined
if __name__ == "__main__":
    app.run(debug=True)