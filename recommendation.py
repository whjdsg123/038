import numpy as np
from collections import defaultdict
from datetime import datetime, timedelta
from models import User, Movie, Rating, Review
from extensions import db
import threading

class RecommendationCache:
    _instance = None
    _lock = threading.Lock()
    
    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._init_cache()
        return cls._instance
    
    def _init_cache(self):
        self.similarity_matrix = {}
        self.user_recommendations = {}
        self.last_update = None
        self.update_interval = timedelta(hours=1)
        self.movie_ratings_cache = None
    
    def should_update(self):
        if self.last_update is None:
            return True
        return datetime.utcnow() - self.last_update > self.update_interval
    
    def update_cache(self, force=False):
        if not force and not self.should_update():
            return False
        
        with self._lock:
            all_ratings = Rating.query.filter_by(is_approved=True).all()
            
            movie_ratings = defaultdict(dict)
            for rating in all_ratings:
                movie_ratings[rating.movie_id][rating.user_id] = rating.rating
            
            self.movie_ratings_cache = movie_ratings
            
            movie_ids = list(movie_ratings.keys())
            for i, mid1 in enumerate(movie_ids):
                for mid2 in movie_ids[i+1:]:
                    sim = calculate_similarity(movie_ratings[mid1], movie_ratings[mid2])
                    if mid1 not in self.similarity_matrix:
                        self.similarity_matrix[mid1] = {}
                    if mid2 not in self.similarity_matrix:
                        self.similarity_matrix[mid2] = {}
                    self.similarity_matrix[mid1][mid2] = sim
                    self.similarity_matrix[mid2][mid1] = sim
            
            self.last_update = datetime.utcnow()
            return True
    
    def get_similar_movies(self, movie_id, top_n=10):
        if movie_id not in self.similarity_matrix:
            return []
        
        similar = sorted(
            self.similarity_matrix[movie_id].items(),
            key=lambda x: x[1],
            reverse=True
        )
        return similar[:top_n]
    
    def invalidate_user_cache(self, user_id):
        if user_id in self.user_recommendations:
            del self.user_recommendations[user_id]

def calculate_similarity(movie1_ratings, movie2_ratings):
    common_users = set(movie1_ratings.keys()) & set(movie2_ratings.keys())
    if len(common_users) == 0:
        return 0
    
    n = len(common_users)
    
    sum1 = sum([movie1_ratings[user] for user in common_users])
    sum2 = sum([movie2_ratings[user] for user in common_users])
    
    sum1_sq = sum([pow(movie1_ratings[user], 2) for user in common_users])
    sum2_sq = sum([pow(movie2_ratings[user], 2) for user in common_users])
    
    p_sum = sum([movie1_ratings[user] * movie2_ratings[user] for user in common_users])
    
    num = p_sum - (sum1 * sum2 / n)
    den = np.sqrt((sum1_sq - pow(sum1, 2) / n) * (sum2_sq - pow(sum2, 2) / n))
    
    if den == 0:
        return 0
    
    return num / den

def get_cold_start_recommendations(top_n=10):
    return Movie.query.order_by(
        Movie.average_rating.desc(),
        Movie.rating_count.desc()
    ).limit(top_n).all()

def get_hybrid_recommendations(user_id, top_n=10, use_cache=True):
    cache = RecommendationCache()
    
    user_ratings = Rating.query.filter_by(user_id=user_id, is_approved=True).all()
    rating_count = len(user_ratings)
    
    cold_start_threshold = 3
    
    if rating_count < cold_start_threshold:
        return get_cold_start_recommendations(top_n)
    
    if use_cache and user_id in cache.user_recommendations:
        recs = cache.user_recommendations[user_id]
        if len(recs) >= top_n:
            return recs[:top_n]
    
    if use_cache:
        cache.update_cache()
    
    user_rated_movies = {r.movie_id: r.rating for r in user_ratings}
    
    movie_ratings = cache.movie_ratings_cache
    if movie_ratings is None:
        all_ratings = Rating.query.filter_by(is_approved=True).all()
        movie_ratings = defaultdict(dict)
        for rating in all_ratings:
            movie_ratings[rating.movie_id][rating.user_id] = rating.rating
    
    similar_movies = defaultdict(float)
    similar_movie_count = defaultdict(int)
    
    for rated_movie_id, user_rating in user_rated_movies.items():
        for other_movie_id in movie_ratings:
            if other_movie_id == rated_movie_id:
                continue
            if other_movie_id in user_rated_movies:
                continue
            
            if use_cache and rated_movie_id in cache.similarity_matrix:
                similarity = cache.similarity_matrix[rated_movie_id].get(other_movie_id, 0)
            else:
                if rated_movie_id in movie_ratings and other_movie_id in movie_ratings:
                    similarity = calculate_similarity(
                        movie_ratings[rated_movie_id],
                        movie_ratings[other_movie_id]
                    )
                else:
                    similarity = 0
            
            if similarity > 0:
                similar_movies[other_movie_id] += similarity * user_rating
                similar_movie_count[other_movie_id] += 1
    
    for movie_id in similar_movies:
        if similar_movie_count[movie_id] > 0:
            similar_movies[movie_id] /= similar_movie_count[movie_id]
    
    sorted_movies = sorted(similar_movies.items(), key=lambda x: x[1], reverse=True)
    
    recommendation_ids = [movie_id for movie_id, _ in sorted_movies[:top_n]]
    
    if len(recommendation_ids) < top_n:
        additional_movies = Movie.query.filter(
            Movie.id.notin_(user_rated_movies.keys()),
            Movie.id.notin_(recommendation_ids)
        ).order_by(
            Movie.average_rating.desc(),
            Movie.rating_count.desc()
        ).limit(top_n - len(recommendation_ids)).all()
        recommendation_ids.extend([m.id for m in additional_movies])
    
    recommendations = []
    for movie_id in recommendation_ids:
        movie = Movie.query.get(movie_id)
        if movie:
            recommendations.append(movie)
    
    if use_cache:
        cache.user_recommendations[user_id] = recommendations
    
    return recommendations[:top_n]

def get_recommendations(user_id, top_n=10):
    return get_hybrid_recommendations(user_id, top_n, use_cache=True)

def incremental_update(new_rating):
    cache = RecommendationCache()
    
    movie_id = new_rating.movie_id
    user_id = new_rating.user_id
    rating_value = new_rating.rating
    
    if cache.movie_ratings_cache is None:
        cache.movie_ratings_cache = defaultdict(dict)
    
    if movie_id not in cache.movie_ratings_cache:
        cache.movie_ratings_cache[movie_id] = {}
    cache.movie_ratings_cache[movie_id][user_id] = rating_value
    
    if movie_id not in cache.similarity_matrix:
        cache.similarity_matrix[movie_id] = {}
    
    for other_movie_id in cache.movie_ratings_cache:
        if other_movie_id == movie_id:
            continue
        
        if other_movie_id not in cache.similarity_matrix:
            cache.similarity_matrix[other_movie_id] = {}
        
        sim = calculate_similarity(
            cache.movie_ratings_cache[movie_id],
            cache.movie_ratings_cache[other_movie_id]
        )
        cache.similarity_matrix[movie_id][other_movie_id] = sim
        cache.similarity_matrix[other_movie_id][movie_id] = sim
    
    cache.invalidate_user_cache(user_id)
    
    return True

def refresh_recommendations():
    cache = RecommendationCache()
    return cache.update_cache(force=True)

def get_rating_distribution(movie_id=None):
    from sqlalchemy import func
    
    query = db.session.query(
        Rating.rating,
        func.count(Rating.id).label('count')
    ).filter_by(is_approved=True)
    
    if movie_id:
        query = query.filter_by(movie_id=movie_id)
    
    distribution = query.group_by(Rating.rating).order_by(Rating.rating).all()
    
    result = {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}
    for rating, count in distribution:
        result[rating] = count
    
    return result
