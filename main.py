from fastapi import FastAPI, HTTPException, status, Form, UploadFile, File
from typing import Optional, List, Annotated # Import Annotated for clarity
from pydantic import BaseModel, Field
import httpx
import os
import cloudinary
import cloudinary.uploader # Needed for image uploads
import random
from bson.objectid import ObjectId

# Import your database and utility functions
from db import recipes_collection
from utils import replace_mongo_id


# --- Metatags for API documentation ---
tags_metadata = [
    {"name": "Home"},
    {"name": "Recipes", "description": "Endpoints for searching recipes."},
    {"name": "Favorites", "description": "Endpoints for managing favorite recipes."},
    {"name": "Meal Plan", "description": "Endpoints for creating a weekly meal plan."},
]



# TheMealDB API Key
TheMealDB_API_KEY = os.getenv("THEMEALDB_API_KEY")

# Cloudinary Configuration (Ensure your .env has CLOUD_NAME, API_KEY, API_SECRET)
cloudinary.config(
    cloud_name=os.getenv("CLOUD_NAME"),
    api_key=os.getenv("API_KEY"),
    api_secret=os.getenv("API_SECRET")
)

# Pydantic Models 

class Ingredient(BaseModel):
    name: str
    measure: str

class RecipeModel(BaseModel):
    recipe_name: str = Field(..., description="The name of the recipe.")
    ingredient_list: List[Ingredient] = Field(..., description="A list of ingredients and their measures.")
    instructions: str = Field(..., description="The recipe's instructions.")
    user_notes: Optional[str] = Field(None, description="User's personal notes on the recipe.")
    image_url: Optional[str] = Field(None, description="URL of the recipe's image.")

    class Config:
        json_encoders = {ObjectId: str}
        populate_by_name = True
        json_schema_extra = {
            "example": {
                "recipe_name": "Beef and Mustard Pie",
                "ingredient_list": [{"name": "Beef", "measure": "1.5kg"}, {"name": "Plain Flour", "measure": "250g"}],
                "instructions": "Preheat the oven...",
                "user_notes": "Added more salt to the recipe.",
                "image_url": "https://example.com/beef_pie.jpg"
            }
        }

# --- FastAPI App Initialization ---
app = FastAPI(
    title="🥗Recipe Finder API",
    description="An API for finding and saving recipes.",
    openapi_tags=tags_metadata
)


# Home endpoints
@app.get("/", tags=["Home"])
async def get_home():
    # A simple root endpoint to confirm the API is running.
    return {"message": "Welcome to the Recipe Finder API!"}



# Helper Functions
async def get_recipe_from_themealdb(ingredient: str) -> Optional[dict]:
   
    # Searches for a recipe on TheMealDB by ingredient and returns full details.
   
    try:
        base_url = "https://www.themealdb.com/api/json/v1/1/"
        
        # Step 1: Search for meals by ingredient
        search_url = f"{base_url}filter.php?i={ingredient}"
        async with httpx.AsyncClient() as client:
            response = await client.get(search_url)
            response.raise_for_status()
            search_data = response.json()
            
        if not search_data.get("meals"):
            return None
        
        # Step 2: Get full details for the first meal found
        meal_id = search_data["meals"][0]["idMeal"]
        lookup_url = f"{base_url}lookup.php?i={meal_id}"
        
        async with httpx.AsyncClient() as client:
            response = await client.get(lookup_url)
            response.raise_for_status()
            full_recipe_data = response.json()
            
            return full_recipe_data["meals"][0]
            
    except httpx.RequestError as e:
        print(f"TheMealDB API request failed: {e}")
        return None


# Endpoints



@app.get("/recipes/{ingredient}", tags=["Recipes"])
async def search_recipes(ingredient: str):
    
    # Searches for a recipe on TheMealDB by ingredient.
    
    recipe_data = await get_recipe_from_themealdb(ingredient)
    if not recipe_data:
        raise HTTPException(status_code=404, detail="No recipes found with that ingredient.")
    
    # Extract ingredients and measures into a list
    ingredient_list = []
    for i in range(1, 21):
        ingredient_name = recipe_data.get(f"strIngredient{i}")
        measure = recipe_data.get(f"strMeasure{i}")
        if ingredient_name and ingredient_name.strip():
            ingredient_list.append({"name": ingredient_name, "measure": measure})

    # Prepare data for Pydantic model with only the specified fields
    try:
        recipe_model = RecipeModel(
            recipe_name=recipe_data.get("strMeal"),
            ingredient_list=ingredient_list,
            instructions=recipe_data.get("strInstructions"),
            # TheMealDB often provides a "strMealThumb" for images
            image_url=recipe_data.get("strMealThumb")
        )
        return recipe_model
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error processing recipe data: {e}")

@app.post("/recipes/favorites", tags=["Favorites"], status_code=status.HTTP_201_CREATED)
async def add_favorite_recipe(
    recipe_name: Annotated[str, Form()],
    instructions: Annotated[str, Form()],
    user_notes: Annotated[str, Form(description="User's personal notes for this recipe.")],
    # For simplicity, we'll take ingredients/measures as comma-separated strings and parse them.
    ingredients_str: Annotated[str, Form(description="Comma-separated ingredients (e.g., 'Beef,Plain Flour')")],
    measures_str: Annotated[str, Form(description="Comma-separated measures (e.g., '1.5kg,250g)')")],
    recipe_image: Annotated[UploadFile, File()]
):
    """
    Saves a recipe to the favorites list in the database.
    Requires user_notes, ingredients, and allows an image upload.
    """
    if not user_notes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User notes are required to save a favorite recipe."
        )
    
    # Parse ingredients and measures
    ingredients = ingredients_str.split(',')
    measures = measures_str.split(',')
    
    if len(ingredients) != len(measures):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Mismatch between number of ingredients and measures."
        )
    
    ingredient_list = [Ingredient(name=ingredients[i].strip(), measure=measures[i].strip()) for i in range(len(ingredients))]

    # Check for duplicates by recipe_name (assuming it's unique enough for favorites)
    existing_recipe = recipes_collection.find_one({"recipe_name": recipe_name})
    if existing_recipe:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This recipe is already in your favorites.")

    # Upload the image to Cloudinary
    try:
        upload_result = cloudinary.uploader.upload(recipe_image.file)
        image_url = upload_result["secure_url"]
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, 
            detail=f"Image upload failed: {e}"
        )

    # Construct the document to insert
    recipe_document = {
        "recipe_name": recipe_name,
        "ingredient_list": [ing.model_dump() for ing in ingredient_list], # Convert Ingredient models to dicts
        "instructions": instructions,
        "user_notes": user_notes,
        "image_url": image_url # Save the Cloudinary URL
    }
    
    result = recipes_collection.insert_one(recipe_document)
    
    return {"message": "Recipe added to favorites!", "id": str(result.inserted_id)}

@app.get("/recipes/favorites", tags=["Favorites"])
async def get_all_favorites():
    """
    Lists all recipes saved as favorites.
    """
    favorites_cursor = recipes_collection.find({})
    favorites_list = [replace_mongo_id(doc) for doc in favorites_cursor]
    return {"favorites": favorites_list}

@app.get("/weekly_meal_plan", tags=["Meal Plan"])
async def get_weekly_meal_plan():
    """
    Picks 7 random favorite recipes for a weekly meal plan.
    """
    all_favorites = list(recipes_collection.find({}))
    
    if len(all_favorites) < 7:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You need at least 7 favorite recipes to create a weekly meal plan."
        )
    
    meal_plan = random.sample(all_favorites, 7)
    
    for recipe in meal_plan:
        replace_mongo_id(recipe)
        
    return {"weekly_meal_plan": meal_plan}