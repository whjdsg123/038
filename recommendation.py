import numpy as np
from collections import defaultdict
from models import User, Movie, Rating
from extensions import db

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

def get_recommendations(user_id, top_n=10):
    user_ratings = Rating.query.filter_by(user_id=user_id).all()
    
    if not user_ratings:
        return Movie.query.order_by(Movie.id.desc()).limit(top_n).all()
    
    user_rated_movies = {r.movie_id: r.rating for r in user_ratings}
    
    all_ratings = Rating.query.all()
    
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
            
            similarity = calculate_similarity(
                movie_ratings[rated_movie_id],
                movie_ratings[other_movie_id]
            )
            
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
        ).order_by(Movie.id.desc()).limit(top_n - len(recommendation_ids)).all()
        recommendation_ids.extend([m.id for m in additional_movies])
    
    recommendations = []
    for movie_id in recommendation_ids:
        movie = Movie.query.get(movie_id)
        if movie:
            recommendations.append(movie)
    
    return recommendations[:top_n]
