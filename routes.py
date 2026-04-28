from flask import render_template, redirect, url_for, flash, request, session
from flask_login import login_user, logout_user, login_required, current_user
from app import app, db
from models import User, Movie, Rating, Admin
from app import get_recommendations
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy import func, desc

@app.route('/')
@app.route('/index')
def index():
    page = request.args.get('page', 1, type=int)
    
    search_query = request.args.get('search', '', type=str)
    
    if search_query:
        movies = Movie.query.filter(
            Movie.title.contains(search_query) | 
            Movie.genre.contains(search_query) |
            Movie.director.contains(search_query)
        ).paginate(page=page, per_page=app.config['MOVIES_PER_PAGE'], error_out=False)
    else:
        movies = Movie.query.paginate(page=page, per_page=app.config['MOVIES_PER_PAGE'], error_out=False)
    
    hot_movies = db.session.query(
        Movie,
        func.count(Rating.id).label('rating_count'),
        func.avg(Rating.rating).label('avg_rating')
    ).outerjoin(Rating).group_by(Movie.id).order_by(
        desc('avg_rating'), desc('rating_count')
    ).limit(10).all()
    
    hot_movies_list = []
    for movie, rating_count, avg_rating in hot_movies:
        movie.rating_count = rating_count
        movie.calculated_avg = round(avg_rating, 1) if avg_rating else 0
        hot_movies_list.append(movie)
    
    recommendations = []
    if current_user.is_authenticated and not isinstance(current_user, Admin):
        recommendations = get_recommendations(current_user.id, app.config['RECOMMENDATION_COUNT'])
    
    return render_template('index.html',
                          movies=movies,
                          hot_movies=hot_movies_list,
                          recommendations=recommendations,
                          search_query=search_query)

@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('index'))
    
    if request.method == 'POST':
        username = request.form.get('username')
        email = request.form.get('email')
        password = request.form.get('password')
        confirm_password = request.form.get('confirm_password')
        
        if not all([username, email, password, confirm_password]):
            flash('请填写所有必填字段', 'danger')
            return redirect(url_for('register'))
        
        if password != confirm_password:
            flash('两次密码输入不一致', 'danger')
            return redirect(url_for('register'))
        
        if User.query.filter_by(username=username).first():
            flash('用户名已存在', 'danger')
            return redirect(url_for('register'))
        
        if User.query.filter_by(email=email).first():
            flash('邮箱已被注册', 'danger')
            return redirect(url_for('register'))
        
        user = User(
            username=username,
            email=email,
            password_hash=generate_password_hash(password)
        )
        db.session.add(user)
        db.session.commit()
        
        flash('注册成功！请登录', 'success')
        return redirect(url_for('login'))
    
    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('index'))
    
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        remember = request.form.get('remember', False)
        
        if not all([username, password]):
            flash('请填写用户名和密码', 'danger')
            return redirect(url_for('login'))
        
        user = User.query.filter_by(username=username).first()
        
        if user and user.check_password(password):
            login_user(user, remember=remember)
            session.permanent = True
            flash('登录成功！', 'success')
            next_page = request.args.get('next')
            return redirect(next_page or url_for('index'))
        else:
            flash('用户名或密码错误', 'danger')
    
    return render_template('login.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    flash('已退出登录', 'info')
    return redirect(url_for('index'))

@app.route('/movie/<int:movie_id>')
def movie_detail(movie_id):
    movie = Movie.query.get_or_404(movie_id)
    
    user_rating = None
    if current_user.is_authenticated and not isinstance(current_user, Admin):
        user_rating = Rating.query.filter_by(user_id=current_user.id, movie_id=movie_id).first()
    
    ratings = Rating.query.filter_by(movie_id=movie_id).order_by(Rating.created_at.desc()).all()
    
    avg_rating = movie.average_rating
    rating_count = movie.rating_count
    
    return render_template('movie_detail.html',
                          movie=movie,
                          user_rating=user_rating,
                          ratings=ratings,
                          avg_rating=avg_rating,
                          rating_count=rating_count)

@app.route('/rate/<int:movie_id>', methods=['POST'])
@login_required
def rate_movie(movie_id):
    if isinstance(current_user, Admin):
        flash('管理员不能评分', 'danger')
        return redirect(url_for('movie_detail', movie_id=movie_id))
    
    movie = Movie.query.get_or_404(movie_id)
    rating_value = request.form.get('rating', type=int)
    
    if not rating_value or rating_value < 1 or rating_value > 5:
        flash('请选择1-5星评分', 'danger')
        return redirect(url_for('movie_detail', movie_id=movie_id))
    
    existing_rating = Rating.query.filter_by(
        user_id=current_user.id,
        movie_id=movie_id
    ).first()
    
    if existing_rating:
        existing_rating.rating = rating_value
        flash('评分已更新', 'success')
    else:
        new_rating = Rating(
            user_id=current_user.id,
            movie_id=movie_id,
            rating=rating_value
        )
        db.session.add(new_rating)
        flash('评分成功', 'success')
    
    db.session.commit()
    
    return redirect(url_for('movie_detail', movie_id=movie_id))

@app.route('/my_ratings')
@login_required
def my_ratings():
    if isinstance(current_user, Admin):
        flash('请使用普通用户登录', 'danger')
        return redirect(url_for('index'))
    
    page = request.args.get('page', 1, type=int)
    ratings = Rating.query.filter_by(user_id=current_user.id).order_by(
        Rating.updated_at.desc()
    ).paginate(page=page, per_page=10, error_out=False)
    
    return render_template('my_ratings.html', ratings=ratings)

@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if current_user.is_authenticated and isinstance(current_user, Admin):
        return redirect(url_for('admin_dashboard'))
    
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        remember = request.form.get('remember', False)
        
        if not all([username, password]):
            flash('请填写用户名和密码', 'danger')
            return redirect(url_for('admin_login'))
        
        admin = Admin.query.filter_by(username=username).first()
        
        if admin and admin.check_password(password):
            login_user(admin, remember=remember)
            flash('管理员登录成功！', 'success')
            return redirect(url_for('admin_dashboard'))
        else:
            flash('用户名或密码错误', 'danger')
    
    return render_template('admin_login.html')

@app.route('/admin/dashboard')
@login_required
def admin_dashboard():
    if not isinstance(current_user, Admin):
        flash('请先以管理员身份登录', 'danger')
        return redirect(url_for('admin_login'))
    
    movie_count = Movie.query.count()
    user_count = User.query.count()
    rating_count = Rating.query.count()
    
    recent_ratings = Rating.query.order_by(Rating.created_at.desc()).limit(10).all()
    
    return render_template('admin_dashboard.html',
                          movie_count=movie_count,
                          user_count=user_count,
                          rating_count=rating_count,
                          recent_ratings=recent_ratings)

@app.route('/admin/movies')
@login_required
def admin_movies():
    if not isinstance(current_user, Admin):
        flash('请先以管理员身份登录', 'danger')
        return redirect(url_for('admin_login'))
    
    page = request.args.get('page', 1, type=int)
    search_query = request.args.get('search', '', type=str)
    
    if search_query:
        movies = Movie.query.filter(
            Movie.title.contains(search_query) | 
            Movie.genre.contains(search_query)
        ).order_by(Movie.id.desc()).paginate(page=page, per_page=15, error_out=False)
    else:
        movies = Movie.query.order_by(Movie.id.desc()).paginate(page=page, per_page=15, error_out=False)
    
    return render_template('admin_movies.html', movies=movies, search_query=search_query)

@app.route('/admin/movie/add', methods=['GET', 'POST'])
@login_required
def admin_add_movie():
    if not isinstance(current_user, Admin):
        flash('请先以管理员身份登录', 'danger')
        return redirect(url_for('admin_login'))
    
    if request.method == 'POST':
        title = request.form.get('title')
        genre = request.form.get('genre')
        director = request.form.get('director')
        description = request.form.get('description')
        release_year = request.form.get('release_year', type=int)
        duration = request.form.get('duration', type=int)
        poster = request.form.get('poster')
        
        if not title:
            flash('电影标题为必填项', 'danger')
            return redirect(url_for('admin_add_movie'))
        
        movie = Movie(
            title=title,
            genre=genre,
            director=director,
            description=description,
            release_year=release_year if release_year else None,
            duration=duration if duration else None,
            poster=poster
        )
        db.session.add(movie)
        db.session.commit()
        
        flash('电影添加成功！', 'success')
        return redirect(url_for('admin_movies'))
    
    return render_template('admin_movie_form.html', movie=None)

@app.route('/admin/movie/<int:movie_id>/edit', methods=['GET', 'POST'])
@login_required
def admin_edit_movie(movie_id):
    if not isinstance(current_user, Admin):
        flash('请先以管理员身份登录', 'danger')
        return redirect(url_for('admin_login'))
    
    movie = Movie.query.get_or_404(movie_id)
    
    if request.method == 'POST':
        movie.title = request.form.get('title', movie.title)
        movie.genre = request.form.get('genre', movie.genre)
        movie.director = request.form.get('director', movie.director)
        movie.description = request.form.get('description', movie.description)
        
        release_year = request.form.get('release_year')
        movie.release_year = int(release_year) if release_year else None
        
        duration = request.form.get('duration')
        movie.duration = int(duration) if duration else None
        
        movie.poster = request.form.get('poster', movie.poster)
        
        db.session.commit()
        flash('电影信息已更新！', 'success')
        return redirect(url_for('admin_movies'))
    
    return render_template('admin_movie_form.html', movie=movie)

@app.route('/admin/movie/<int:movie_id>/delete', methods=['POST'])
@login_required
def admin_delete_movie(movie_id):
    if not isinstance(current_user, Admin):
        flash('请先以管理员身份登录', 'danger')
        return redirect(url_for('admin_login'))
    
    movie = Movie.query.get_or_404(movie_id)
    db.session.delete(movie)
    db.session.commit()
    
    flash('电影已删除！', 'success')
    return redirect(url_for('admin_movies'))

@app.route('/admin/users')
@login_required
def admin_users():
    if not isinstance(current_user, Admin):
        flash('请先以管理员身份登录', 'danger')
        return redirect(url_for('admin_login'))
    
    page = request.args.get('page', 1, type=int)
    search_query = request.args.get('search', '', type=str)
    
    if search_query:
        users = User.query.filter(
            User.username.contains(search_query) | 
            User.email.contains(search_query)
        ).order_by(User.id.desc()).paginate(page=page, per_page=15, error_out=False)
    else:
        users = User.query.order_by(User.id.desc()).paginate(page=page, per_page=15, error_out=False)
    
    return render_template('admin_users.html', users=users, search_query=search_query)

@app.route('/admin/user/<int:user_id>/delete', methods=['POST'])
@login_required
def admin_delete_user(user_id):
    if not isinstance(current_user, Admin):
        flash('请先以管理员身份登录', 'danger')
        return redirect(url_for('admin_login'))
    
    user = User.query.get_or_404(user_id)
    db.session.delete(user)
    db.session.commit()
    
    flash('用户已删除！', 'success')
    return redirect(url_for('admin_users'))

@app.route('/hot')
def hot_movies():
    page = request.args.get('page', 1, type=int)
    
    hot_movies_paginated = db.session.query(
        Movie,
        func.count(Rating.id).label('rating_count'),
        func.avg(Rating.rating).label('avg_rating')
    ).outerjoin(Rating).group_by(Movie.id).order_by(
        desc('avg_rating'), desc('rating_count')
    ).paginate(page=page, per_page=app.config['MOVIES_PER_PAGE'], error_out=False)
    
    movies_list = []
    for movie, rating_count, avg_rating in hot_movies_paginated.items:
        movie.rating_count = rating_count
        movie.calculated_avg = round(avg_rating, 1) if avg_rating else 0
        movies_list.append(movie)
    
    return render_template('hot.html',
                          movies=hot_movies_paginated,
                          movies_list=movies_list)
