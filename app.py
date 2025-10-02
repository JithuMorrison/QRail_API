from flask import Flask, request, jsonify
from flask_cors import CORS
from flask_bcrypt import Bcrypt
from flask_jwt_extended import JWTManager, create_access_token, jwt_required, get_jwt_identity
from pymongo import MongoClient
from datetime import datetime, timedelta
import os
from bson import ObjectId
import random
import string
import json

app = Flask(__name__)
app.config['JWT_SECRET_KEY'] = 'your-secret-key-change-in-production'
app.config['JWT_ACCESS_TOKEN_EXPIRES'] = timedelta(hours=24)

CORS(app)
bcrypt = Bcrypt(app)
jwt = JWTManager(app)

# MongoDB connection
client = MongoClient('mongodb://localhost:27017/')
db = client['qr_tracking_system']

# Collections
users_collection = db['users']
batches_collection = db['batches']
scans_collection = db['scans']

class JSONEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, ObjectId):
            return str(obj)
        return super(JSONEncoder, self).default(obj)

app.json_encoder = JSONEncoder

# Helper function to generate batch number
def generate_batch_number():
    date_str = datetime.now().strftime("%Y%m%d")
    random_str = ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))
    return f"BATCH-{date_str}-{random_str}"

# Auth routes
@app.route('/api/register', methods=['POST'])
def register():
    try:
        data = request.get_json()
        
        # Check if user already exists
        if users_collection.find_one({'email': data['email']}):
            return jsonify({'message': 'User already exists'}), 400
        
        # Hash password
        hashed_password = bcrypt.generate_password_hash(data['password']).decode('utf-8')
        
        # Create user document
        user = {
            'name': data['name'],
            'email': data['email'],
            'password': hashed_password,
            'role': data['role'],
            'organization': data['organization'],
            'location': data.get('location', ''),
            'createdAt': datetime.utcnow()
        }
        
        # Insert user
        result = users_collection.insert_one(user)
        user['_id'] = str(result.inserted_id)
        
        # Remove password from response
        del user['password']
        
        return jsonify({'message': 'User created successfully', 'user': user}), 201
        
    except Exception as e:
        return jsonify({'message': str(e)}), 500

@app.route('/api/login', methods=['POST'])
def login():
    try:
        data = request.get_json()
        
        # Find user
        user = users_collection.find_one({'email': data['email']})
        if not user or not bcrypt.check_password_hash(user['password'], data['password']):
            return jsonify({'message': 'Invalid credentials'}), 401
        
        # Create access token
        access_token = create_access_token(identity=str(user['_id']))
        
        # Prepare user data for response
        user_data = {
            '_id': str(user['_id']),
            'name': user['name'],
            'email': user['email'],
            'role': user['role'],
            'organization': user['organization'],
            'location': user.get('location', '')
        }
        
        return jsonify({
            'message': 'Login successful',
            'token': access_token,  # Changed from 'access_token' to 'token'
            'user': user_data
        }), 200
        
    except Exception as e:
        return jsonify({'message': str(e)}), 500

# Vendor routes
@app.route('/api/vendor/batch', methods=['POST'])
@jwt_required()
def create_batch():
    try:
        current_user_id = get_jwt_identity()
        data = request.get_json()
        
        # Verify user is a vendor
        user = users_collection.find_one({'_id': ObjectId(current_user_id)})
        if not user or user.get('role') != 'vendor':
            return jsonify({'message': 'Access denied. Vendor role required.'}), 403
        
        # Validate required fields
        required_fields = ['materialType', 'warranty', 'fittingType', 'qrCount']
        for field in required_fields:
            if field not in data or not data[field]:
                return jsonify({'message': f'Missing required field: {field}'}), 422
        
        # Generate batch number
        batch_number = generate_batch_number()
        
        # Create batch document
        batch = {
            'batchNumber': batch_number,
            'vendorId': current_user_id,
            'vendorName': user.get('name', 'Unknown Vendor'),
            'vendorOrganization': user.get('organization', 'Unknown Organization'),
            'materialType': data['materialType'],
            'warranty': int(data['warranty']),
            'fittingType': data['fittingType'],
            'qrCount': int(data['qrCount']),
            'createdDate': datetime.utcnow(),
            'status': 'created',
            'generatedQrs': []
        }
        
        # Generate QR data (ObjectIds)
        for i in range(batch['qrCount']):
            object_id = ObjectId()
            batch['generatedQrs'].append({
                'objectId': str(object_id),
                'qrIndex': i + 1,
                'generatedAt': datetime.utcnow(),
                'status': 'generated'
            })
        
        # Insert batch
        result = batches_collection.insert_one(batch)
        batch['_id'] = str(result.inserted_id)
        
        return jsonify({
            'message': 'Batch created successfully',
            'batch': batch
        }), 201
        
    except Exception as e:
        return jsonify({'message': str(e)}), 500

@app.route('/api/vendor/batches', methods=['GET'])
@jwt_required()
def get_vendor_batches():
    try:
        current_user_id = get_jwt_identity()
        
        # Get batches for current vendor
        batches = list(batches_collection.find(
            {'vendorId': current_user_id}
        ).sort('createdDate', -1))
        
        # Convert ObjectIds to strings
        for batch in batches:
            batch['_id'] = str(batch['_id'])
        
        return jsonify(batches), 200
        
    except Exception as e:
        return jsonify({'message': str(e)}), 500

# Depot routes
@app.route('/api/depot/batch/<object_id>', methods=['GET'])
@jwt_required()
def get_batch_details(object_id):
    try:
        # Find batch containing the objectId
        batch = batches_collection.find_one({
            'generatedQrs.objectId': object_id
        })
        
        if not batch:
            return jsonify({'message': 'Batch not found'}), 404
        
        # Get vendor details
        vendor = users_collection.find_one({'_id': ObjectId(batch['vendorId'])})
        
        batch_details = {
            'objectId': object_id,
            'batchNumber': batch['batchNumber'],
            'materialType': batch['materialType'],
            'vendorId': batch['vendorId'],
            'vendorName': vendor['name'] if vendor else 'Unknown',
            'createdDate': batch['createdDate'],
            'warranty': batch['warranty'],
            'fittingType': batch['fittingType']
        }
        
        return jsonify(batch_details), 200
        
    except Exception as e:
        return jsonify({'message': str(e)}), 500

@app.route('/api/depot/scan', methods=['POST'])
@jwt_required()
def record_depot_scan():
    try:
        current_user_id = get_jwt_identity()
        data = request.get_json()
        
        # Verify user is depot staff
        user = users_collection.find_one({'_id': ObjectId(current_user_id)})
        if user['role'] != 'depot':
            return jsonify({'message': 'Access denied'}), 403
        
        # Create scan record
        scan_record = {
            'objectId': data['objectId'],
            'scannedBy': current_user_id,
            'role': 'depot',
            'timestamp': datetime.utcnow(),
            'depotId': data['depotId'],
            'location': data['location'],
            'storeArea': data['storeArea'],
            'rackNo': data['rackNo'],
            'scanType': 'depot_receival'
        }
        
        # Insert scan record
        scans_collection.insert_one(scan_record)
        
        return jsonify({'message': 'Scan recorded successfully'}), 201
        
    except Exception as e:
        return jsonify({'message': str(e)}), 500

# Installation routes
@app.route('/api/installation/scan', methods=['POST'])
@jwt_required()
def record_installation_scan():
    try:
        current_user_id = get_jwt_identity()
        data = request.get_json()
        
        # Verify user is installation crew
        user = users_collection.find_one({'_id': ObjectId(current_user_id)})
        if user['role'] != 'installation':
            return jsonify({'message': 'Access denied'}), 403
        
        # Create scan record
        scan_record = {
            'objectId': data['objectId'],
            'scannedBy': current_user_id,
            'role': 'installation',
            'timestamp': datetime.utcnow(),
            'gpsLocation': data['gpsLocation'],
            'trackId': data['trackId'],
            'installationNotes': data['installationNotes'],
            'scanType': 'installation'
        }
        
        # Insert scan record
        scans_collection.insert_one(scan_record)
        
        return jsonify({'message': 'Installation recorded successfully'}), 201
        
    except Exception as e:
        return jsonify({'message': str(e)}), 500
    
# Add this route to your Flask app after the existing routes

@app.route('/api/inspector/scan', methods=['POST'])
@jwt_required()
def record_inspection_scan():
    try:
        current_user_id = get_jwt_identity()
        data = request.get_json()
        
        # Verify user is inspector
        user = users_collection.find_one({'_id': ObjectId(current_user_id)})
        if not user or user.get('role') != 'inspector':
            return jsonify({'message': 'Access denied. Inspector role required.'}), 403
        
        # Validate required fields
        required_fields = ['objectId', 'status']
        for field in required_fields:
            if field not in data or not data[field]:
                return jsonify({'message': f'Missing required field: {field}'}), 422
        
        # Validate status value
        valid_statuses = ['approved', 'pending', 'needs-repair', 'rejected']
        if data['status'] not in valid_statuses:
            return jsonify({'message': f'Invalid status. Must be one of: {", ".join(valid_statuses)}'}), 422
        
        # Check if batch exists with this objectId
        batch = batches_collection.find_one({
            'generatedQrs.objectId': data['objectId']
        })
        
        if not batch:
            return jsonify({'message': 'Batch not found for the provided objectId'}), 404
        
        # Create inspection scan record
        inspection_record = {
            'objectId': data['objectId'],
            'scannedBy': current_user_id,
            'role': 'inspector',
            'timestamp': datetime.utcnow(),
            'status': data['status'],
            'scanType': 'inspection',
            'inspectorId': current_user_id,
            'inspectorName': user.get('name', 'Unknown Inspector'),
            'inspectorOrganization': user.get('organization', 'Unknown Organization'),
            'notes': data.get('notes', ''),
            'damages': data.get('damages', ''),
            'correctiveActions': data.get('correctiveActions', ''),
            'images': data.get('images', [])  # In production, you'd store image URLs after uploading to cloud storage
        }
        
        # Insert inspection record
        result = scans_collection.insert_one(inspection_record)
        inspection_record['_id'] = str(result.inserted_id)
        
        # Update the QR status in the batch
        batches_collection.update_one(
            {
                '_id': batch['_id'],
                'generatedQrs.objectId': data['objectId']
            },
            {
                '$set': {
                    'generatedQrs.$.status': f'inspected_{data["status"]}',
                    'generatedQrs.$.inspectedAt': datetime.utcnow(),
                    'generatedQrs.$.inspectorId': current_user_id
                }
            }
        )
        
        return jsonify({
            'message': 'Inspection recorded successfully',
            'inspection': inspection_record
        }), 201
        
    except Exception as e:
        return jsonify({'message': str(e)}), 500

# Additional route to get inspector's inspection history
@app.route('/api/inspector/inspections', methods=['GET'])
@jwt_required()
def get_inspector_inspections():
    try:
        current_user_id = get_jwt_identity()
        
        # Verify user is inspector
        user = users_collection.find_one({'_id': ObjectId(current_user_id)})
        if not user or user.get('role') != 'inspector':
            return jsonify({'message': 'Access denied. Inspector role required.'}), 403
        
        # Get pagination parameters
        page = int(request.args.get('page', 1))
        per_page = int(request.args.get('per_page', 20))
        
        # Get inspections by this inspector
        inspections = list(scans_collection.find(
            {'scannedBy': current_user_id, 'role': 'inspector'}
        ).sort('timestamp', -1).skip((page - 1) * per_page).limit(per_page))
        
        total = scans_collection.count_documents({
            'scannedBy': current_user_id, 
            'role': 'inspector'
        })
        
        # Convert ObjectIds to strings and format response
        for inspection in inspections:
            inspection['_id'] = str(inspection['_id'])
            
            # Get batch details for each inspection
            batch = batches_collection.find_one({
                'generatedQrs.objectId': inspection['objectId']
            })
            if batch:
                inspection['batchDetails'] = {
                    'batchNumber': batch.get('batchNumber'),
                    'materialType': batch.get('materialType'),
                    'vendorName': batch.get('vendorName')
                }
        
        return jsonify({
            'inspections': inspections,
            'total': total,
            'page': page,
            'per_page': per_page,
            'total_pages': (total + per_page - 1) // per_page
        }), 200
        
    except Exception as e:
        return jsonify({'message': str(e)}), 500

# Route to get inspection statistics
@app.route('/api/inspector/stats', methods=['GET'])
@jwt_required()
def get_inspection_stats():
    try:
        current_user_id = get_jwt_identity()
        
        # Verify user is inspector
        user = users_collection.find_one({'_id': ObjectId(current_user_id)})
        if not user or user.get('role') != 'inspector':
            return jsonify({'message': 'Access denied. Inspector role required.'}), 403
        
        # Get statistics for this inspector
        stats = {
            'total_inspections': scans_collection.count_documents({
                'scannedBy': current_user_id, 
                'role': 'inspector'
            }),
            'approved': scans_collection.count_documents({
                'scannedBy': current_user_id, 
                'role': 'inspector',
                'status': 'approved'
            }),
            'pending': scans_collection.count_documents({
                'scannedBy': current_user_id, 
                'role': 'inspector',
                'status': 'pending'
            }),
            'needs_repair': scans_collection.count_documents({
                'scannedBy': current_user_id, 
                'role': 'inspector',
                'status': 'needs-repair'
            }),
            'rejected': scans_collection.count_documents({
                'scannedBy': current_user_id, 
                'role': 'inspector',
                'status': 'rejected'
            })
        }
        
        return jsonify(stats), 200
        
    except Exception as e:
        return jsonify({'message': str(e)}), 500

# Batch history route
@app.route('/api/batch/<object_id>', methods=['GET'])
@jwt_required()
def get_batch_history(object_id):
    try:
        # Get batch details
        batch = batches_collection.find_one({
            'generatedQrs.objectId': object_id
        })
        
        if not batch:
            return jsonify({'message': 'Batch not found'}), 404
        
        # Get all scan records for this objectId
        scans = list(scans_collection.find({'objectId': object_id}).sort('timestamp', 1))
        
        # Prepare response
        history = {
            'objectId': object_id,
            'batchDetails': {
                'batchNumber': batch['batchNumber'],
                'materialType': batch['materialType'],
                'createdDate': batch['createdDate'],
                'vendorId': batch['vendorId']
            },
            'scans': []
        }
        
        for scan in scans:
            user = users_collection.find_one({'_id': ObjectId(scan['scannedBy'])})
            scan_data = {
                'timestamp': scan['timestamp'],
                'role': scan['role'],
                'scannedBy': user['name'] if user else 'Unknown',
                'scanType': scan['scanType']
            }
            
            # Add role-specific data
            if scan['role'] == 'depot':
                scan_data.update({
                    'location': scan.get('location'),
                    'storeArea': scan.get('storeArea'),
                    'rackNo': scan.get('rackNo')
                })
            elif scan['role'] == 'installation':
                scan_data.update({
                    'gpsLocation': scan.get('gpsLocation'),
                    'trackId': scan.get('trackId'),
                    'installationNotes': scan.get('installationNotes')
                })
            
            history['scans'].append(scan_data)
        
        return jsonify(history), 200
        
    except Exception as e:
        return jsonify({'message': str(e)}), 500

if __name__ == '__main__':
    app.run(debug=True, port=5000)