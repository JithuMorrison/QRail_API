from flask import Flask, request, jsonify
from flask_cors import CORS
from flask_bcrypt import Bcrypt
from flask_jwt_extended import JWTManager, create_access_token, jwt_required, get_jwt_identity
from pymongo import MongoClient
import re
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

@app.route('/api/maintenance/work-orders', methods=['POST'])
@jwt_required()
def create_work_order():
    try:
        current_user_id = get_jwt_identity()
        data = request.get_json()
        
        # Verify user is inspector or maintenance
        user = users_collection.find_one({'_id': ObjectId(current_user_id)})
        if not user or user.get('role') not in ['inspector', 'maintenance']:
            return jsonify({'message': 'Access denied. Inspector or Maintenance role required.'}), 403
        
        # Validate required fields
        required_fields = ['title', 'defectType', 'priority', 'assignedTo', 'dueDate', 'description']
        for field in required_fields:
            if field not in data or not data[field]:
                return jsonify({'message': f'Missing required field: {field}'}), 422
        
        # Generate work order ID
        work_order_id = f"WO-{datetime.now().strftime('%Y%m%d')}-{random.randint(1000, 9999)}"
        
        # Create work order document
        work_order = {
            'id': work_order_id,
            'title': data['title'],
            'defectType': data['defectType'],
            'priority': data['priority'],
            'status': 'pending',
            'assignedTo': data['assignedTo'],
            'dueDate': datetime.fromisoformat(data['dueDate'].replace('Z', '+00:00')),
            'estimatedDuration': data.get('estimatedDuration', ''),
            'description': data['description'],
            'requiredTools': data.get('requiredTools', []),
            'safetyRequirements': data.get('safetyRequirements', []),
            'chainage': data.get('chainage'),
            'defectId': data.get('defectId'),
            'createdBy': current_user_id,
            'createdByName': user.get('name', 'Unknown User'),
            'createdFrom': user.get('role'),
            'progress': 0,
            'createdAt': datetime.utcnow(),
            'updatedAt': datetime.utcnow()
        }
        
        # Insert work order
        result = db.work_orders.insert_one(work_order)
        work_order['_id'] = str(result.inserted_id)
        
        # If created from defect, update defect status
        if data.get('defectId'):
            db.defects.update_one(
                {'defectId': data['defectId']},
                {'$set': {
                    'workOrderId': work_order_id,
                    'status': 'work_order_created'
                }}
            )
        
        return jsonify({
            'message': 'Work order created successfully',
            'workOrder': work_order
        }), 201
        
    except Exception as e:
        return jsonify({'message': str(e)}), 500

@app.route('/api/maintenance/work-orders', methods=['GET'])
@jwt_required()
def get_work_orders():
    try:
        current_user_id = get_jwt_identity()
        
        # Get query parameters
        page = int(request.args.get('page', 1))
        per_page = int(request.args.get('per_page', 20))
        status = request.args.get('status', 'all')
        
        # Build query based on user role
        user = users_collection.find_one({'_id': ObjectId(current_user_id)})
        if user.get('role') == 'inspector':
            query = {'createdBy': current_user_id}
        else:
            query = {}  # Maintenance can see all work orders
        
        if status != 'all':
            query['status'] = status
        
        # Get work orders
        work_orders = list(db.work_orders.find(query)
                         .sort('createdAt', -1)
                         .skip((page - 1) * per_page)
                         .limit(per_page))
        
        total = db.work_orders.count_documents(query)
        
        # Convert ObjectIds and dates
        for wo in work_orders:
            wo['_id'] = str(wo['_id'])
            wo['dueDate'] = wo['dueDate'].isoformat() if isinstance(wo['dueDate'], datetime) else wo['dueDate']
            wo['createdAt'] = wo['createdAt'].isoformat() if isinstance(wo['createdAt'], datetime) else wo['createdAt']
            wo['updatedAt'] = wo['updatedAt'].isoformat() if isinstance(wo['updatedAt'], datetime) else wo['updatedAt']
        
        return jsonify({
            'workOrders': work_orders,
            'total': total,
            'page': page,
            'per_page': per_page
        }), 200
        
    except Exception as e:
        return jsonify({'message': str(e)}), 500

# FIXED: This route should use the work order ID (like WO-20241231-1234)
@app.route('/api/maintenance/work-orders/<work_order_id>', methods=['GET'])
@jwt_required()
def get_work_order(work_order_id):
    try:
        # Try to find by custom ID first (WO-20241231-1234)
        work_order = db.work_orders.find_one({'id': work_order_id})
        
        # If not found by custom ID, try by MongoDB _id
        if not work_order:
            try:
                work_order = db.work_orders.find_one({'_id': ObjectId(work_order_id)})
            except:
                work_order = None
        
        if not work_order:
            return jsonify({'message': 'Work order not found'}), 404
        
        # Convert dates and ObjectId
        work_order['_id'] = str(work_order['_id'])
        if isinstance(work_order.get('dueDate'), datetime):
            work_order['dueDate'] = work_order['dueDate'].isoformat()
        if isinstance(work_order.get('createdAt'), datetime):
            work_order['createdAt'] = work_order['createdAt'].isoformat()
        if isinstance(work_order.get('updatedAt'), datetime):
            work_order['updatedAt'] = work_order['updatedAt'].isoformat()
        
        return jsonify(work_order), 200
        
    except Exception as e:
        return jsonify({'message': str(e)}), 500

@app.route('/api/maintenance/work-orders/<work_order_id>', methods=['PUT'])
@jwt_required()
def update_work_order(work_order_id):
    try:
        current_user_id = get_jwt_identity()
        data = request.get_json()
        
        # Verify user is maintenance
        user = users_collection.find_one({'_id': ObjectId(current_user_id)})
        if not user or user.get('role') != 'maintenance':
            return jsonify({'message': 'Access denied. Maintenance role required.'}), 403
        
        # Create update data
        update_data = {
            'progress': data.get('progress', 0),
            'status': data.get('status', 'in-progress'),
            'updatedAt': datetime.utcnow()
        }
        
        # Remove None values
        update_data = {k: v for k, v in update_data.items() if v is not None}
        
        # Update work order - try by custom ID first
        result = db.work_orders.update_one(
            {'id': work_order_id},
            {'$set': update_data}
        )
        
        # If not found by custom ID, try by MongoDB _id
        if result.modified_count == 0:
            try:
                result = db.work_orders.update_one(
                    {'_id': ObjectId(work_order_id)},
                    {'$set': update_data}
                )
            except:
                result = None
        
        if result and result.modified_count == 0:
            return jsonify({'message': 'Work order not found or no changes made'}), 404
        
        # Create progress update record
        progress_update = {
            'workOrderId': work_order_id,
            'progress': data.get('progress', 0),
            'status': data.get('status', 'in-progress'),
            'notes': data.get('notes', ''),
            'updatedBy': current_user_id,
            'updatedByName': user.get('name', 'Unknown User'),
            'timestamp': datetime.utcnow()
        }
        
        db.work_order_updates.insert_one(progress_update)
        
        return jsonify({'message': 'Work order updated successfully'}), 200
        
    except Exception as e:
        return jsonify({'message': str(e)}), 500

@app.route('/api/maintenance/work-orders/<work_order_id>/updates', methods=['GET'])
@jwt_required()
def get_work_order_updates(work_order_id):
    try:
        updates = list(db.work_order_updates.find({'workOrderId': work_order_id})
                     .sort('timestamp', -1))
        
        # Convert ObjectIds and dates
        for update in updates:
            update['_id'] = str(update['_id'])
            if isinstance(update.get('timestamp'), datetime):
                update['timestamp'] = update['timestamp'].isoformat()
        
        return jsonify(updates), 200
        
    except Exception as e:
        return jsonify({'message': str(e)}), 500

# Add this route for maintenance statistics
@app.route('/api/maintenance/stats', methods=['GET'])
@jwt_required()
def get_maintenance_stats():
    try:
        current_user_id = get_jwt_identity()
        
        # Verify user is maintenance
        user = users_collection.find_one({'_id': ObjectId(current_user_id)})
        if not user or user.get('role') != 'maintenance':
            return jsonify({'message': 'Access denied. Maintenance role required.'}), 403
        
        # Calculate statistics
        total_work_orders = db.work_orders.count_documents({})
        completed_wo = db.work_orders.count_documents({'status': 'completed'})
        in_progress_wo = db.work_orders.count_documents({'status': 'in-progress'})
        pending_wo = db.work_orders.count_documents({'status': 'pending'})
        critical_wo = db.work_orders.count_documents({'priority': 'critical'})
        
        # Calculate on-time completion (simplified)
        completed_orders = list(db.work_orders.find({'status': 'completed'}))
        on_time = 0
        current_time = datetime.utcnow()
        
        for order in completed_orders:
            due_date = order.get('dueDate')
            if isinstance(due_date, datetime) and current_time <= due_date:
                on_time += 1
        
        on_time_completion = (on_time / completed_wo * 100) if completed_wo > 0 else 0
        
        stats = {
            'workOrdersCompleted': completed_wo,
            'activeWorkOrders': in_progress_wo + pending_wo,
            'onTimeCompletion': round(on_time_completion, 1),
            'avgRepairTime': 4.2,  # This would require more complex calculation
            'criticalRepairs': critical_wo,
            'preventiveMaintenance': db.work_orders.count_documents({'defectType': 'preventive'}),
            'backlogTasks': pending_wo,
            'resourceUtilization': 78  # Simplified calculation
        }
        
        return jsonify(stats), 200
        
    except Exception as e:
        return jsonify({'message': str(e)}), 500

# Chatbot Route
@app.route('/api/chatbot/query', methods=['POST'])
@jwt_required()
def chatbot_query():
    try:
        current_user_id = get_jwt_identity()
        data = request.get_json()
        
        user_query = data.get('query', '').lower()
        user = users_collection.find_one({'_id': ObjectId(current_user_id)})
        user_role = user.get('role', 'user')
        
        # Sample responses based on query patterns
        response = generate_chatbot_response(user_query, user_role, current_user_id)
        
        return jsonify({
            'response': response,
            'timestamp': datetime.utcnow().isoformat()
        }), 200
        
    except Exception as e:
        return jsonify({'message': str(e)}), 500

def generate_chatbot_response(query, user_role, user_id):
    """Generate chatbot response based on user query and role"""
    
    # Work order related queries
    if any(word in query for word in ['work order', 'wo-', 'maintenance']):
        if 'status' in query:
            # Extract work order ID from query
            wo_match = re.search(r'wo-[\w-]+', query, re.IGNORECASE)
            if wo_match:
                wo_id = wo_match.group().upper()
                wo = db.work_orders.find_one({'id': wo_id})
                if wo:
                    return f"Work Order {wo_id} is currently {wo['status']} with {wo['progress']}% progress. Assigned to: {wo['assignedTo']}"
                else:
                    return f"Work Order {wo_id} not found."
            else:
                # Get user's work orders
                if user_role == 'inspector':
                    work_orders = list(db.work_orders.find({'createdBy': user_id}).limit(5))
                else:
                    work_orders = list(db.work_orders.find().limit(5))
                
                if work_orders:
                    response = "Recent work orders:\n"
                    for wo in work_orders[:3]:
                        response += f"- {wo['id']}: {wo['title']} ({wo['status']}, {wo['progress']}%)\n"
                    return response
                else:
                    return "No work orders found."
    
    # Defect related queries
    elif any(word in query for word in ['defect', 'issue', 'problem']):
        if user_role == 'inspector':
            defects = list(db.defects.find({'reportedBy': user_id}).limit(5))
            if defects:
                response = "Your recent defects:\n"
                for defect in defects[:3]:
                    status = defect.get('workOrderId', 'No work order created')
                    if status != 'No work order created':
                        status = f"Work Order: {status}"
                    response += f"- {defect['defectId']}: {defect['defectType']} at {defect['chainage']}km ({defect['severity']}) - {status}\n"
                return response
            else:
                return "No defects reported by you."
        else:
            return "Defect reporting is available for inspectors. Please contact your inspector for defect details."
    
    # General queries
    elif any(word in query for word in ['hello', 'hi', 'hey']):
        return f"Hello! I'm your railway maintenance assistant. How can I help you with work orders, defects, or maintenance tasks today?"
    
    elif any(word in query for word in ['help', 'support']):
        return "I can help you with:\n• Work order status and details\n• Defect information\n• Maintenance schedules\n• General railway maintenance queries\n\nJust ask me anything!"
    
    elif any(word in query for word in ['statistics', 'stats', 'analytics']):
        if user_role == 'inspector':
            total_defects = db.defects.count_documents({'reportedBy': user_id})
            work_orders_created = db.work_orders.count_documents({'createdBy': user_id})
            return f"Your statistics:\n• Defects reported: {total_defects}\n• Work orders created: {work_orders_created}"
        elif user_role == 'maintenance':
            total_work_orders = db.work_orders.count_documents({})
            completed_wo = db.work_orders.count_documents({'status': 'completed'})
            in_progress_wo = db.work_orders.count_documents({'status': 'in-progress'})
            return f"Maintenance statistics:\n• Total work orders: {total_work_orders}\n• Completed: {completed_wo}\n• In progress: {in_progress_wo}"
    
    # Default response
    return "I understand you're asking about railway maintenance. I can help you with work orders, defect reports, and maintenance information. Could you please be more specific about what you need?"

if __name__ == '__main__':
    app.run(debug=True, port=5000)