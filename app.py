from flask import Flask, render_template, redirect, url_for, flash, request, session, jsonify
from flask_login import login_user, logout_user, login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from config import Config
from extensions import db, login_manager
from functools import wraps
import os
from datetime import datetime

ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif'}

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)
    
    app.config['UPLOAD_FOLDER'] = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'uploads')
    app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024
    
    os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
    
    db.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = 'login'
    login_manager.login_message = '请先登录以访问此页面'
    
    from models import User, Movie, Rating, Admin, Review
    
    @login_manager.user_loader
    def load_user(user_id):
        user = User.query.get(int(user_id))
        if user:
            return user
        return Admin.query.get(int(user_id))
    
    def admin_required(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if not current_user.is_authenticated or not isinstance(current_user, Admin):
                flash('请先以管理员身份登录', 'danger')
                return redirect(url_for('admin_login'))
            return f(*args, **kwargs)
        return decorated_function
    
    from recommendation import get_recommendations, refresh_recommendations, get_rating_distribution, incremental_update
    from sqlalchemy import func, desc, or_
    
    @app.route('/')
    @app.route('/index')
    def index():
        page = request.args.get('page', 1, type=int)
        search_query = request.args.get('search', '', type=str)
        genre_filter = request.args.get('genre', '', type=str)
        
        query = Movie.query
        if search_query:
            query = query.filter(
                Movie.title.contains(search_query) | 
                Movie.genre.contains(search_query) |
                Movie.director.contains(search_query)
            )
        if genre_filter:
            query = query.filter(Movie.genre.contains(genre_filter))
        
        movies = query.paginate(page=page, per_page=app.config['MOVIES_PER_PAGE'], error_out=False)
        
        all_genres = Movie.get_all_genres()
        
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
        
        is_cold_start = False
        if current_user.is_authenticated and not isinstance(current_user, Admin):
            user_rating_count = Rating.query.filter_by(user_id=current_user.id).count()
            is_cold_start = user_rating_count < 3
        
        return render_template('index.html',
                              movies=movies,
                              hot_movies=hot_movies_list,
                              recommendations=recommendations,
                              search_query=search_query,
                              all_genres=all_genres,
                              selected_genre=genre_filter,
                              is_cold_start=is_cold_start)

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

    @app.route('/profile', methods=['GET', 'POST'])
    @login_required
    def profile():
        if isinstance(current_user, Admin):
            flash('请使用普通用户登录', 'danger')
            return redirect(url_for('index'))
        
        if request.method == 'POST':
            email = request.form.get('email')
            bio = request.form.get('bio')
            current_password = request.form.get('current_password')
            new_password = request.form.get('new_password')
            confirm_password = request.form.get('confirm_password')
            
            if email and email != current_user.email:
                if User.query.filter_by(email=email).first():
                    flash('邮箱已被使用', 'danger')
                    return redirect(url_for('profile'))
                current_user.email = email
            
            current_user.bio = bio
            
            if current_password:
                if not current_user.check_password(current_password):
                    flash('当前密码错误', 'danger')
                    return redirect(url_for('profile'))
                
                if new_password and new_password == confirm_password:
                    current_user.password_hash = generate_password_hash(new_password)
                    flash('密码已更新', 'success')
                elif new_password:
                    flash('两次密码输入不一致', 'danger')
                    return redirect(url_for('profile'))
            
            if 'avatar' in request.files:
                file = request.files['avatar']
                if file and file.filename and allowed_file(file.filename):
                    filename = secure_filename(f"{current_user.id}_{datetime.utcnow().timestamp()}_{file.filename}")
                    filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
                    file.save(filepath)
                    current_user.avatar = url_for('static', filename=f'uploads/{filename}')
            
            db.session.commit()
            flash('个人资料已更新', 'success')
            return redirect(url_for('profile'))
        
        rating_count = Rating.query.filter_by(user_id=current_user.id).count()
        review_count = Review.query.filter_by(user_id=current_user.id).count()
        avg_rating = db.session.query(func.avg(Rating.rating)).filter_by(
            user_id=current_user.id
        ).scalar() or 0
        
        user_stats = {
            'rating_count': rating_count,
            'review_count': review_count,
            'avg_rating': avg_rating
        }
        
        return render_template('profile.html', user_stats=user_stats)

    @app.route('/movie/<int:movie_id>')
    def movie_detail(movie_id):
        movie = Movie.query.get_or_404(movie_id)
        
        user_rating = None
        user_review = None
        if current_user.is_authenticated and not isinstance(current_user, Admin):
            user_rating = Rating.query.filter_by(user_id=current_user.id, movie_id=movie_id).first()
            user_review = Review.query.filter_by(user_id=current_user.id, movie_id=movie_id).first()
        
        reviews = Review.query.filter_by(movie_id=movie_id, is_approved=True).order_by(
            Review.created_at.desc()
        ).limit(20).all()
        
        ratings = Rating.query.filter_by(movie_id=movie_id, is_approved=True).order_by(
            Rating.created_at.desc()
        ).limit(10).all()
        
        avg_rating = movie.average_rating
        rating_count = movie.rating_count
        review_count = movie.review_count
        
        rating_dist = get_rating_distribution(movie_id)
        
        return render_template('movie_detail.html',
                              movie=movie,
                              user_rating=user_rating,
                              user_review=user_review,
                              reviews=reviews,
                              ratings=ratings,
                              avg_rating=avg_rating,
                              rating_count=rating_count,
                              review_count=review_count,
                              rating_dist=rating_dist)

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
            db.session.flush()
            incremental_update(new_rating)
            flash('评分成功', 'success')
        
        db.session.commit()
        
        return redirect(url_for('movie_detail', movie_id=movie_id))

    @app.route('/review/<int:movie_id>', methods=['POST'])
    @login_required
    def add_review(movie_id):
        if isinstance(current_user, Admin):
            flash('管理员不能评论', 'danger')
            return redirect(url_for('movie_detail', movie_id=movie_id))
        
        movie = Movie.query.get_or_404(movie_id)
        content = request.form.get('content', '').strip()
        
        if not content:
            flash('评论内容不能为空', 'danger')
            return redirect(url_for('movie_detail', movie_id=movie_id))
        
        existing_review = Review.query.filter_by(
            user_id=current_user.id,
            movie_id=movie_id
        ).first()
        
        if existing_review:
            existing_review.content = content
            flash('评论已更新', 'success')
        else:
            new_review = Review(
                user_id=current_user.id,
                movie_id=movie_id,
                content=content
            )
            db.session.add(new_review)
            flash('评论发布成功', 'success')
        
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

    @app.route('/refresh_recommendations', methods=['POST'])
    @login_required
    def refresh_recs():
        if isinstance(current_user, Admin):
            refresh_recommendations()
            flash('推荐模型已全局刷新', 'success')
        else:
            from recommendation import RecommendationCache
            cache = RecommendationCache()
            cache.invalidate_user_cache(current_user.id)
            flash('您的推荐列表已刷新', 'success')
        return redirect(request.referrer or url_for('index'))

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
    @admin_required
    def admin_dashboard():
        movie_count = Movie.query.count()
        user_count = User.query.count()
        rating_count = Rating.query.count()
        review_count = Review.query.count()
        
        pending_ratings = Rating.query.filter_by(is_approved=False).count()
        pending_reviews = Review.query.filter_by(is_approved=False).count()
        
        recent_ratings = Rating.query.order_by(Rating.created_at.desc()).limit(10).all()
        recent_reviews = Review.query.order_by(Review.created_at.desc()).limit(10).all()
        
        rating_dist = get_rating_distribution()
        
        pending_count = pending_ratings + pending_reviews
        
        return render_template('admin_dashboard.html',
                              movie_count=movie_count,
                              user_count=user_count,
                              rating_count=rating_count,
                              review_count=review_count,
                              pending_count=pending_count,
                              pending_ratings=pending_ratings,
                              pending_reviews=pending_reviews,
                              recent_ratings=recent_ratings,
                              recent_reviews=recent_reviews,
                              rating_dist=rating_dist)

    @app.route('/admin/movies')
    @login_required
    @admin_required
    def admin_movies():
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
    @admin_required
    def admin_add_movie():
        if request.method == 'POST':
            title = request.form.get('title')
            genre = request.form.get('genre')
            director = request.form.get('director')
            description = request.form.get('description')
            release_year = request.form.get('release_year', type=int)
            duration = request.form.get('duration', type=int)
            
            if not title:
                flash('电影标题为必填项', 'danger')
                return redirect(url_for('admin_add_movie'))
            
            poster = request.form.get('poster_url', '')
            if 'poster_file' in request.files:
                file = request.files['poster_file']
                if file and file.filename and allowed_file(file.filename):
                    filename = secure_filename(f"poster_{datetime.utcnow().timestamp()}_{file.filename}")
                    filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
                    file.save(filepath)
                    poster = url_for('static', filename=f'uploads/{filename}')
            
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
    @admin_required
    def admin_edit_movie(movie_id):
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
            
            poster_url = request.form.get('poster_url')
            if poster_url:
                movie.poster = poster_url
            
            if 'poster_file' in request.files:
                file = request.files['poster_file']
                if file and file.filename and allowed_file(file.filename):
                    filename = secure_filename(f"poster_{movie.id}_{datetime.utcnow().timestamp()}_{file.filename}")
                    filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
                    file.save(filepath)
                    movie.poster = url_for('static', filename=f'uploads/{filename}')
            
            db.session.commit()
            flash('电影信息已更新！', 'success')
            return redirect(url_for('admin_movies'))
        
        return render_template('admin_movie_form.html', movie=movie)

    @app.route('/admin/movie/<int:movie_id>/delete', methods=['POST'])
    @login_required
    @admin_required
    def admin_delete_movie(movie_id):
        movie = Movie.query.get_or_404(movie_id)
        db.session.delete(movie)
        db.session.commit()
        
        flash('电影已删除！', 'success')
        return redirect(url_for('admin_movies'))

    @app.route('/admin/users')
    @login_required
    @admin_required
    def admin_users():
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
    @admin_required
    def admin_delete_user(user_id):
        user = User.query.get_or_404(user_id)
        db.session.delete(user)
        db.session.commit()
        
        flash('用户已删除！', 'success')
        return redirect(url_for('admin_users'))

    @app.route('/admin/ratings')
    @login_required
    @admin_required
    def admin_ratings():
        page = request.args.get('page', 1, type=int)
        show_pending = request.args.get('pending', 'false').lower() == 'true'
        
        query = Rating.query
        if show_pending:
            query = query.filter_by(is_approved=False)
        
        ratings = query.order_by(Rating.created_at.desc()).paginate(page=page, per_page=20, error_out=False)
        pending_count = Rating.query.filter_by(is_approved=False).count()
        
        return render_template('admin_ratings.html', ratings=ratings, show_pending=show_pending, pending_count=pending_count)

    @app.route('/admin/rating/<int:rating_id>/approve', methods=['POST'])
    @login_required
    @admin_required
    def admin_approve_rating(rating_id):
        rating = Rating.query.get_or_404(rating_id)
        rating.is_approved = True
        db.session.commit()
        
        incremental_update(rating)
        flash('评分已通过审核', 'success')
        return redirect(request.referrer or url_for('admin_ratings'))

    @app.route('/admin/rating/<int:rating_id>/delete', methods=['POST'])
    @login_required
    @admin_required
    def admin_delete_rating(rating_id):
        rating = Rating.query.get_or_404(rating_id)
        db.session.delete(rating)
        db.session.commit()
        
        flash('评分已删除', 'success')
        return redirect(request.referrer or url_for('admin_ratings'))

    @app.route('/admin/reviews')
    @login_required
    @admin_required
    def admin_reviews():
        page = request.args.get('page', 1, type=int)
        show_pending = request.args.get('pending', 'false').lower() == 'true'
        
        query = Review.query
        if show_pending:
            query = query.filter_by(is_approved=False)
        
        reviews = query.order_by(Review.created_at.desc()).paginate(page=page, per_page=20, error_out=False)
        pending_count = Review.query.filter_by(is_approved=False).count()
        
        return render_template('admin_reviews.html', reviews=reviews, show_pending=show_pending, pending_count=pending_count)

    @app.route('/admin/review/<int:review_id>/approve', methods=['POST'])
    @login_required
    @admin_required
    def admin_approve_review(review_id):
        review = Review.query.get_or_404(review_id)
        review.is_approved = True
        db.session.commit()
        
        flash('评论已通过审核', 'success')
        return redirect(request.referrer or url_for('admin_reviews'))

    @app.route('/admin/review/<int:review_id>/delete', methods=['POST'])
    @login_required
    @admin_required
    def admin_delete_review(review_id):
        review = Review.query.get_or_404(review_id)
        db.session.delete(review)
        db.session.commit()
        
        flash('评论已删除', 'success')
        return redirect(request.referrer or url_for('admin_reviews'))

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
    
    return app

def init_db(app):
    from models import User, Movie, Rating, Admin, Review
    
    with app.app_context():
        db.create_all()
        
        if Admin.query.count() == 0:
            admin = Admin(
                username='admin',
                email='admin@movie.com',
                password_hash=generate_password_hash('admin123')
            )
            db.session.add(admin)
            db.session.commit()
        
        if Movie.query.count() == 0:
            sample_movies = [
                Movie(title='肖申克的救赎', genre='剧情', director='弗兰克·德拉邦特', 
                      description='一个被冤枉的银行家在肖申克监狱中的希望与救赎之旅。',
                      release_year=1994, duration=142, poster=''),
                Movie(title='霸王别姬', genre='剧情/爱情', director='陈凯歌', 
                      description='两位京剧演员半个世纪的悲欢离合，展现了对传统文化、人的生存状态及人性的思考与领悟。',
                      release_year=1993, duration=171, poster=''),
                Movie(title='阿甘正传', genre='剧情', director='罗伯特·泽米吉斯', 
                      description='一个智商只有75的低能儿，在母亲的教育下，自强不息，最终"傻人有傻福"地得到上天眷顾，在多个领域创造奇迹的励志故事。',
                      release_year=1994, duration=142, poster=''),
                Movie(title='泰坦尼克号', genre='爱情/灾难', director='詹姆斯·卡梅隆', 
                      description='1912年，泰坦尼克号从英国南安普顿出发驶往美国纽约。富家女露丝与穷画家杰克不顾门第悬殊，坠入爱河。然而，一场巨大的灾难正在等待着他们。',
                      release_year=1997, duration=194, poster=''),
                Movie(title='千与千寻', genre='动画/奇幻', director='宫崎骏', 
                      description='少女千寻意外来到神灵异世界后，为了救爸爸妈妈，经历了很多磨难的故事。',
                      release_year=2001, duration=125, poster=''),
                Movie(title='星际穿越', genre='科幻/冒险', director='克里斯托弗·诺兰', 
                      description='在不远的未来，地球环境急剧恶化，人类面临灭绝危机。一队探险家利用他们针对虫洞的新发现，超越人类太空旅行的极限，从而开始在广袤的宇宙中进行星际航行的故事。',
                      release_year=2014, duration=169, poster=''),
                Movie(title='盗梦空间', genre='科幻/动作', director='克里斯托弗·诺兰', 
                      description='道姆·柯布是一位经验老道的窃贼，他在梦境共享技术中是最顶尖的人才。他的专长是在人们做梦时潜入梦境，盗取潜意识中最重要的秘密。',
                      release_year=2010, duration=148, poster=''),
                Movie(title='楚门的世界', genre='剧情/喜剧', director='彼得·威尔', 
                      description='楚门从小到大一直生活在一座叫桃源岛的小城，他是这座小城里的一家保险公司的经纪人，过着与常人完全相同的生活，但他却不知道生活中的每一秒钟都有上千部摄像机在对着他。',
                      release_year=1998, duration=103, poster=''),
                Movie(title='疯狂动物城', genre='动画/喜剧', director='拜伦·霍华德', 
                      description='在一个所有动物和平共处的动物城市，一只兔子朱迪通过自己努力奋斗完成自己儿时的梦想，成为动物警察的故事。',
                      release_year=2016, duration=109, poster=''),
                Movie(title='当幸福来敲门', genre='剧情/励志', director='加布里尔·穆奇诺', 
                      description='克里斯·加诺是一位聪明的医疗器械推销员。他勤奋努力，但始终无法赚到足够的钱让家人过上好日子。妻子琳达最终选择离开，留下他和5岁的儿子克里斯托弗相依为命。',
                      release_year=2006, duration=117, poster=''),
                Movie(title='无间道', genre='犯罪/悬疑', director='刘伟强、麦兆辉', 
                      description='1991年，18岁的三合会会员刘建明听从大哥韩琛的指示，进入警校学习，成为警方卧底。而警校学生陈永仁则被上司选中，进入三合会当卧底。',
                      release_year=2002, duration=101, poster=''),
                Movie(title='教父', genre='犯罪/剧情', director='弗朗西斯·福特·科波拉', 
                      description='1945年夏天，美国本部黑手党科里昂家族首领，"教父"维托·科里昂为小女儿康妮举行了盛大的婚礼。"教父"有三个儿子：好色的长子桑尼，懦弱的次子弗雷德和刚从二战战场回来的小儿子迈克。',
                      release_year=1972, duration=175, poster=''),
                Movie(title='让子弹飞', genre='喜剧/动作', director='姜文', 
                      description='民国年间，花钱捐得县长的马邦德携妻及随从走马上任。途经南国某地，遭劫匪张麻子一伙伏击，随从尽死，只夫妻二人侥幸活命。',
                      release_year=2010, duration=132, poster=''),
                Movie(title='三傻大闹宝莱坞', genre='喜剧/剧情', director='拉库马·希拉尼', 
                      description='法兰、拉杜与兰乔是皇家工程学院的学生，三人共居一室，结为好友。在以严格著称的学院里，兰乔是个非常与众不同的学生，他不死记硬背，甚至还公然顶撞校长"病毒"，质疑他的教学方法。',
                      release_year=2009, duration=170, poster=''),
                Movie(title='我不是药神', genre='剧情/喜剧', director='文牧野', 
                      description='一位不速之客的意外到访，打破了神油店老板程勇的平凡人生，他从一个交不起房租的男性保健品商贩，一跃成为印度仿制药"格列宁"的独家代理商。',
                      release_year=2018, duration=117, poster=''),
                Movie(title='流浪地球', genre='科幻/冒险', director='郭帆', 
                      description='太阳即将毁灭，人类在地球表面建造出巨大的推进器，寻找新的家园。然而宇宙之路危机四伏，为了拯救地球，流浪地球时代的年轻人再次挺身而出，展开争分夺秒的生死之战。',
                      release_year=2019, duration=125, poster='')
            ]
            
            for movie in sample_movies:
                db.session.add(movie)
            db.session.commit()

app = create_app()

if __name__ == '__main__':
    init_db(app)
    app.run(debug=True, port=5000)
