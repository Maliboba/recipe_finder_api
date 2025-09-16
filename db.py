from pymongo import MongoClient
import os
from dotenv import load_dotenv

load_dotenv()

# Connect to MongoDB Atlas Cluster
mongo_client = MongoClient(os.getenv("MONGO_URI"))

# Access the database
recipe_finder_db = mongo_client["recipe_finder_api"]

# Pick a new collection to operate on
recipes_collection = recipe_finder_db["recipes"]


