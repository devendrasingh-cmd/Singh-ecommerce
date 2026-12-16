from django.urls import path
from . import views
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required

urlpatterns = [
    path('register/', views.register, name='register'),
    path('login/', auth_views.LoginView.as_view(
        template_name='store/login.html'
    ), name='login'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('password-reset/', auth_views.PasswordResetView.as_view(
        template_name='store/password_reset_form.html',
        email_template_name='store/password_reset_email.html',
        subject_template_name='store/password_reset_subject.txt',
        success_url='/password-reset/done/'
    ), name='password_reset'),
    path('password-reset/done/', auth_views.PasswordResetDoneView.as_view(
        template_name='store/password_reset_done.html'
    ), name='password_reset_done'),
    path('reset/<uidb64>/<token>/', auth_views.PasswordResetConfirmView.as_view(
        template_name='store/password_reset_confirm.html',
        success_url='/reset/done/'
    ), name='password_reset_confirm'),
    path('reset/done/', auth_views.PasswordResetCompleteView.as_view(
        template_name='store/password_reset_complete.html'
    ), name='password_reset_complete'),
    path('account/', login_required(views.account_view), name='account'),
    path('', login_required(views.home), name='home'),
    path('search/', login_required(views.search_products), name='search_products'),
    path('wishlist/', login_required(views.wishlist_view), name='wishlist'),
    path('wishlist/toggle/<int:pk>/', login_required(views.wishlist_toggle), name='wishlist_toggle'),
    path('product/<int:pk>/', login_required(views.product_detail), name='product_detail'),
    path('product/<int:pk>/review/', login_required(views.submit_review), name='submit_review'),
    path('add-to-cart/<int:pk>/', login_required(views.add_to_cart), name='add_to_cart'),
    path('cart/', login_required(views.cart_view), name='cart'),
    path('cart/update/<int:pk>/', login_required(views.update_cart), name='update_cart'),
    path('checkout/', login_required(views.checkout), name='checkout'),
    path('payment/create/', login_required(views.create_razorpay_order), name='create_razorpay_order'),
    path('payment/verify/', login_required(views.verify_razorpay_payment), name='verify_razorpay_payment'),
    path('order-success/<int:pk>/', login_required(views.order_success), name='order_success'),
]


