from flask import request, jsonify, session
from database import get_db_connection
import datetime
import random
import json

def get_products():
    try:
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = connection.cursor()
        cursor.execute('SELECT * FROM products WHERE is_active = TRUE ORDER BY category, name')
        
        products = cursor.fetchall()
        cursor.close()
        connection.close()
        
        products_list = []
        for product in products:
            products_list.append({
                'product_id': product[0],
                'name': product[1],
                'category': product[2],
                'description': product[3],
                'price': float(product[4]),
                'stock_quantity': product[5],
                'specifications': json.loads(product[6]) if product[6] else {},
                'images': json.loads(product[7]) if product[7] else []
            })
        
        return jsonify({'products': products_list}), 200
        
    except Exception as e:
        current_time = datetime.datetime.now().strftime('%H:%M:%S %d/%m/%Y')
        print(f"Get products error: {e} at {current_time}")
        return jsonify({'error': 'Failed to fetch products'}), 500

def add_to_cart():
    try:
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401
        
        data = request.get_json()
        product_id = data.get('product_id')
        quantity = data.get('quantity', 1)
        user_id = session['user_id']
        
        if not product_id:
            return jsonify({'error': 'Product ID is required'}), 400
        
        try:
            quantity = int(quantity)
            if quantity <= 0:
                return jsonify({'error': 'Quantity must be positive'}), 400
        except ValueError:
            return jsonify({'error': 'Invalid quantity'}), 400
        
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = connection.cursor()
        
        cursor.execute('SELECT id, quantity FROM cart WHERE user_id = %s AND product_id = %s', 
                      (user_id, product_id))
        existing_item = cursor.fetchone()
        
        if existing_item:
            new_quantity = existing_item[1] + quantity
            cursor.execute('UPDATE cart SET quantity = %s WHERE id = %s', 
                          (new_quantity, existing_item[0]))
        else:
            cursor.execute('INSERT INTO cart (user_id, product_id, quantity) VALUES (%s, %s, %s)',
                          (user_id, product_id, quantity))
        
        connection.commit()
        cursor.close()
        connection.close()
        
        return jsonify({'message': 'Item added to cart successfully'}), 200
        
    except Exception as e:
        current_time = datetime.datetime.now().strftime('%H:%M:%S %d/%m/%Y')
        print(f"Add to cart error: {e} at {current_time}")
        return jsonify({'error': 'Failed to add item to cart'}), 500

def process_payment():
    try:
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401
        
        data = request.get_json()
        order_type = data.get('order_type', 'project')
        total_amount = data.get('total_amount')
        project_id = data.get('project_id')
        user_id = session['user_id']
        
        if not total_amount:
            return jsonify({'error': 'Total amount is required'}), 400
        
        try:
            total_amount = float(total_amount)
            if total_amount <= 0:
                return jsonify({'error': 'Total amount must be positive'}), 400
        except ValueError:
            return jsonify({'error': 'Invalid total amount'}), 400
        
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = connection.cursor()
        
        order_number = f"UB3D-{datetime.datetime.now().strftime('%Y%m%d')}-{random.randint(1000, 9999)}"
        
        cursor.execute('''
            INSERT INTO orders (user_id, project_id, order_number, order_type, total_amount, payment_status, order_status)
            VALUES (%s, %s, %s, %s, %s, 'completed', 'approved')
        ''', (user_id, project_id, order_number, order_type, total_amount))
        
        order_id = cursor.lastrowid
        
        if order_type == 'project' and project_id:
            cursor.execute('UPDATE projects SET status = "approved" WHERE id = %s', (project_id,))
        
        if order_type == 'product':
            cursor.execute('DELETE FROM cart WHERE user_id = %s', (user_id,))
        
        connection.commit()
        cursor.close()
        connection.close()
        
        return jsonify({
            'message': 'Payment processed successfully',
            'order_id': order_id,
            'order_number': order_number
        }), 200
        
    except Exception as e:
        current_time = datetime.datetime.now().strftime('%H:%M:%S %d/%m/%Y')
        print(f"Payment processing error: {e} at {current_time}")
        return jsonify({'error': 'Payment processing failed'}), 500