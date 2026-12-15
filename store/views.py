from django.shortcuts import render, get_object_or_404, redirect
from django.conf import settings
from django.http import JsonResponse
from django.urls import reverse
from django import forms
from django.contrib.auth import login, get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.views.decorators.http import require_POST
from django.db import transaction
from django.db.models import Avg, Count
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
import logging
from decimal import Decimal, ROUND_HALF_UP
import razorpay
from .models import Product, ProductVariant, Order, OrderItem, Review

logger = logging.getLogger(__name__)



def home(request):
    products = Product.objects.filter(
        available=True
    ).order_by('-created_at')[:8]

    category_sections = [
        ('men', 'Men', 'men'),
        ('women', 'Women', 'women'),
        ('kids', 'Kids', 'kids'),
    ]

    wishlist_ids = request.session.get('wishlist', [])

    return render(request, 'store/home.html', {
        'products': products,
        'category_sections': category_sections,
        'wishlist_ids': wishlist_ids,
    })


def product_detail(request, pk):
    product = get_object_or_404(Product, pk=pk, available=True)
    variants = product.variants.filter(stock__gt=0).order_by('size', 'color')
    reviews = product.reviews.filter(is_approved=True)
    review_stats = reviews.aggregate(
        average_rating=Avg('rating'),
        review_count=Count('id')
    )

    return render(request, 'store/product_detail.html', {
        'product': product,
        'variants': variants,
        'reviews': reviews,
        'average_rating': review_stats['average_rating'] or 0,
        'review_count': review_stats['review_count'],
        'review_submitted': request.GET.get('review_submitted') == '1',
    })


@require_POST
def submit_review(request, pk):
    product = get_object_or_404(Product, pk=pk, available=True)

    customer_name = request.POST.get('customer_name', '').strip()
    title = request.POST.get('title', '').strip()
    comment = request.POST.get('comment', '').strip()

    try:
        rating = int(request.POST.get('rating', '0'))
    except (TypeError, ValueError):
        rating = 0

    if (
        customer_name and len(customer_name) <= 100
        and title and len(title) <= 150
        and comment and 1 <= rating <= 5
    ):
        Review.objects.create(
            product=product,
            customer_name=customer_name,
            rating=rating,
            title=title,
            comment=comment,
            is_approved=False
        )
        return redirect(f'/product/{product.pk}/?review_submitted=1')

    return redirect(f'/product/{product.pk}/?review_error=1')


@require_POST
def add_to_cart(request, pk):
    product = get_object_or_404(Product, pk=pk, available=True)

    try:
        variant_id = int(request.POST.get('variant_id', ''))
    except (TypeError, ValueError):
        return redirect('product_detail', pk=pk)

    variant = get_object_or_404(
        ProductVariant,
        pk=variant_id,
        product=product
    )

    try:
        quantity = int(request.POST.get('quantity', 1))
    except (TypeError, ValueError):
        quantity = 1

    if quantity < 1 or variant.stock < 1:
        return redirect('product_detail', pk=pk)

    cart = request.session.get('cart', {})
    key = str(variant.pk)
    current = int(cart.get(key, 0))
    cart[key] = min(current + quantity, variant.stock)

    request.session['cart'] = cart
    return redirect('cart')


def cart_view(request):
    cart = request.session.get('cart', {})
    variants = ProductVariant.objects.filter(
        pk__in=cart.keys(),
        product__available=True
    ).select_related('product')

    items = []
    total = 0

    for variant in variants:
        quantity = int(cart.get(str(variant.pk), 0))

        if quantity < 1:
            continue

        product = variant.product
        price = (
            product.discount_price
            if product.discount_price is not None
            else product.price
        )
        subtotal = price * quantity
        total += subtotal

        items.append({
            'variant': variant,
            'product': product,
            'quantity': quantity,
            'subtotal': subtotal,
        })

    return render(request, 'store/cart.html', {
        'items': items,
        'total': total
    })


@require_POST
def update_cart(request, pk):
    cart = request.session.get('cart', {})
    key = str(pk)
    action = request.POST.get('action')

    variant = get_object_or_404(ProductVariant, pk=pk)

    if action == 'remove':
        cart.pop(key, None)
    elif action == 'increase':
        current = int(cart.get(key, 0))
        cart[key] = min(current + 1, variant.stock)
    elif action == 'decrease':
        quantity = int(cart.get(key, 0)) - 1
        if quantity <= 0:
            cart.pop(key, None)
        else:
            cart[key] = quantity

    request.session['cart'] = cart
    return redirect('cart')


def checkout(request):
    cart = request.session.get('cart', {})

    if not cart:
        return redirect('cart')

    def checkout_context(error=None):
        variants = ProductVariant.objects.filter(
            pk__in=cart.keys(),
            product__available=True
        ).select_related('product')

        items = []
        total = 0

        for variant in variants:
            quantity = int(cart.get(str(variant.pk), 0))
            if quantity < 1:
                continue

            product = variant.product
            price = (
                product.discount_price
                if product.discount_price is not None
                else product.price
            )
            subtotal = price * quantity
            total += subtotal

            items.append({
                'variant': variant,
                'product': product,
                'quantity': quantity,
                'price': price,
                'subtotal': subtotal,
            })

        return {
            'items': items,
            'total': total,
            'error': error,
        }

    if request.method == 'POST':
        name = request.POST.get('customer_name', '').strip()
        phone = request.POST.get('phone', '').strip()
        email = request.POST.get('email', '').strip()
        address = request.POST.get('address', '').strip()

        if not name or not phone or not email or not address:
            return render(
                request,
                'store/checkout.html',
                checkout_context('Please fill all fields.')
            )

        try:
            validate_email(email)
        except ValidationError:
            return render(
                request,
                'store/checkout.html',
                checkout_context('Please enter a valid email address.')
            )

        try:
            with transaction.atomic():
                order = Order.objects.create(
                    user=request.user if request.user.is_authenticated else None,
                    customer_name=name,
                    phone=phone,
                    email=email,
                    address=address,
                    total_amount=0
                )

                total = 0

                for variant_id, qty in cart.items():
                    variant = ProductVariant.objects.select_for_update().select_related(
                        'product'
                    ).get(
                        pk=int(variant_id),
                        product__available=True
                    )

                    quantity = int(qty)

                    if quantity < 1 or quantity > variant.stock:
                        raise ValueError('Insufficient variant stock')

                    product = variant.product
                    price = (
                        product.discount_price
                        if product.discount_price is not None
                        else product.price
                    )

                    OrderItem.objects.create(
                        order=order,
                        product=product,
                        variant=variant,
                        product_name=product.name,
                        price=price,
                        quantity=quantity,
                        size=variant.size,
                        color=variant.color
                    )

                    total += price * quantity
                    variant.stock -= quantity
                    variant.save(update_fields=['stock'])

                order.total_amount = total
                order.payment_method = 'cod'
                order.stock_deducted = True
                order.save(update_fields=[
                    'total_amount', 'payment_method', 'stock_deducted'
                ])

            try:
                order_items = OrderItem.objects.filter(order=order)
                email_lines = [
                    f"Hello {order.customer_name},",
                    "",
                    "Thank you for shopping with SINGH GARMENTS.",
                    f"Your order number is #{order.pk}.",
                    "",
                    "Order details:"
                ]

                for item in order_items:
                    email_lines.append(
                        f"- {item.product_name} | Size: {item.size} | "
                        f"Color: {item.color} | Quantity: {item.quantity} | "
                        f"Price: Rs. {item.price}"
                    )

                email_lines.extend([
                    "",
                    f"Total Amount: Rs. {order.total_amount}",
                    "",
                    "Thank you,",
                    "SINGH GARMENTS"
                ])

                send_mail(
                    subject=f"Order Confirmation #{order.pk} - SINGH GARMENTS",
                    message="\n".join(email_lines),
                    from_email=None,
                    recipient_list=[order.email],
                    fail_silently=False
                )
            except Exception:
                logger.exception(
                    "Order confirmation email failed for order %s",
                    order.pk
                )

            request.session['cart'] = {}
            request.session['cart_options'] = {}
            request.session['last_order_id'] = order.pk

            return redirect('order_success', pk=order.pk)

        except (ProductVariant.DoesNotExist, ValueError):
            return render(
                request,
                'store/checkout.html',
                checkout_context(
                    'A product variant is unavailable or stock is insufficient. Please check your cart.'
                )
            )

    return render(
        request,
        'store/checkout.html',
        checkout_context()
    )




@require_POST
def create_razorpay_order(request):
    cart = request.session.get('cart', {})

    if not cart:
        return JsonResponse({'error': 'Your cart is empty.'}, status=400)

    name = request.POST.get('customer_name', '').strip()
    phone = request.POST.get('phone', '').strip()
    email = request.POST.get('email', '').strip()
    address = request.POST.get('address', '').strip()

    if not all([name, phone, email, address]):
        return JsonResponse({'error': 'Please fill all delivery fields.'}, status=400)

    try:
        validate_email(email)
    except ValidationError:
        return JsonResponse({'error': 'Please enter a valid email address.'}, status=400)

    if not settings.RAZORPAY_KEY_ID or not settings.RAZORPAY_KEY_SECRET:
        return JsonResponse({'error': 'Online payment is not configured.'}, status=503)

    order = None

    try:
        with transaction.atomic():
            order = Order.objects.create(
                user=request.user if request.user.is_authenticated else None,
                customer_name=name,
                phone=phone,
                email=email,
                address=address,
                total_amount=Decimal('0.00'),
                payment_method='razorpay',
                payment_status='pending',
                stock_deducted=False
            )

            total = Decimal('0.00')

            for variant_id, qty in cart.items():
                variant = ProductVariant.objects.select_for_update().select_related(
                    'product'
                ).get(pk=int(variant_id), product__available=True)

                quantity = int(qty)
                if quantity < 1 or quantity > variant.stock:
                    raise ValueError('Insufficient stock')

                product = variant.product
                price = (
                    product.discount_price
                    if product.discount_price is not None
                    else product.price
                )

                OrderItem.objects.create(
                    order=order,
                    product=product,
                    variant=variant,
                    product_name=product.name,
                    price=price,
                    quantity=quantity,
                    size=variant.size,
                    color=variant.color
                )
                total += price * quantity

            if total <= 0:
                raise ValueError('Invalid order total')

            order.total_amount = total.quantize(Decimal('0.01'))
            order.save(update_fields=['total_amount'])

        amount_paise = int(
            (order.total_amount * 100).quantize(
                Decimal('1'), rounding=ROUND_HALF_UP
            )
        )

        client = razorpay.Client(
            auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET)
        )

        payment_order = client.order.create(data={
            'amount': amount_paise,
            'currency': 'INR',
            'receipt': f'sg-{order.pk}'
        })

        order.razorpay_order_id = payment_order['id']
        order.save(update_fields=['razorpay_order_id'])

        request.session['pending_payment_order_id'] = order.pk

        return JsonResponse({
            'key': settings.RAZORPAY_KEY_ID,
            'amount': amount_paise,
            'currency': 'INR',
            'razorpay_order_id': payment_order['id'],
            'internal_order_id': order.pk,
            'customer_name': order.customer_name,
            'email': order.email,
            'phone': order.phone
        })

    except (ProductVariant.DoesNotExist, ValueError):
        if order:
            order.delete()
        return JsonResponse({
            'error': 'A product is unavailable or stock is insufficient. Please review your cart.'
        }, status=400)

    except Exception:
        logger.exception("Could not create Razorpay order")
        if order:
            order.delete()
        return JsonResponse({
            'error': 'Unable to start online payment. Please try again.'
        }, status=502)


@require_POST
def verify_razorpay_payment(request):
    order_id = request.POST.get('order_id', '').strip()
    payment_id = request.POST.get('razorpay_payment_id', '').strip()
    razorpay_order_id = request.POST.get('razorpay_order_id', '').strip()
    signature = request.POST.get('razorpay_signature', '').strip()

    if not all([order_id, payment_id, razorpay_order_id, signature]):
        return JsonResponse({'success': False, 'error': 'Payment details are incomplete.'}, status=400)

    try:
        order = Order.objects.get(pk=int(order_id))
    except (Order.DoesNotExist, ValueError):
        return JsonResponse({'success': False, 'error': 'Order not found.'}, status=404)

    if request.session.get('pending_payment_order_id') != order.pk:
        return JsonResponse({'success': False, 'error': 'Order session expired.'}, status=403)

    if order.user_id and (
        not request.user.is_authenticated or order.user_id != request.user.pk
    ):
        return JsonResponse({'success': False, 'error': 'Not authorised.'}, status=403)

    if order.payment_method != 'razorpay' or order.razorpay_order_id != razorpay_order_id:
        return JsonResponse({'success': False, 'error': 'Payment order mismatch.'}, status=400)

    if order.payment_status == 'paid' and order.stock_deducted:
        request.session['last_order_id'] = order.pk
        return JsonResponse({
            'success': True,
            'redirect_url': reverse('order_success', kwargs={'pk': order.pk})
        })

    client = razorpay.Client(
        auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET)
    )

    try:
        client.utility.verify_payment_signature({
            'razorpay_order_id': razorpay_order_id,
            'razorpay_payment_id': payment_id,
            'razorpay_signature': signature,
        })
    except Exception:
        logger.exception("Razorpay signature verification failed for order %s", order.pk)
        return JsonResponse({'success': False, 'error': 'Payment verification failed.'}, status=400)

    stock_error = False
    send_confirmation_email = False

    try:
        with transaction.atomic():
            locked_order = Order.objects.select_for_update().get(pk=order.pk)

            if locked_order.payment_status == 'paid' and locked_order.stock_deducted:
                pass
            else:
                for item in locked_order.items.all():
                    if not item.variant_id:
                        stock_error = True
                        break

                    variant = ProductVariant.objects.select_for_update().get(
                        pk=item.variant_id
                    )

                    if variant.stock < item.quantity:
                        stock_error = True
                        break

                if not stock_error:
                    for item in locked_order.items.all():
                        variant = ProductVariant.objects.select_for_update().get(
                            pk=item.variant_id
                        )
                        variant.stock -= item.quantity
                        variant.save(update_fields=['stock'])

                    locked_order.payment_status = 'paid'
                    locked_order.razorpay_payment_id = payment_id
                    locked_order.stock_deducted = True
                    locked_order.status = 'processing'
                    locked_order.save(update_fields=[
                        'payment_status', 'razorpay_payment_id',
                        'stock_deducted', 'status'
                    ])
                    send_confirmation_email = True
                else:
                    locked_order.payment_status = 'paid'
                    locked_order.razorpay_payment_id = payment_id
                    locked_order.save(update_fields=[
                        'payment_status', 'razorpay_payment_id'
                    ])

    except Exception:
        logger.exception("Payment finalisation failed for order %s", order.pk)
        return JsonResponse({'success': False, 'error': 'Could not finalise the order. Please contact the store.'}, status=500)

    if stock_error:
        logger.error("Payment received but stock unavailable for order %s. Manual review/refund required.", order.pk)
        return JsonResponse({
            'success': False,
            'error': 'Payment was received, but stock is unavailable. Please contact the store for assistance.'
        }, status=409)

    order.refresh_from_db()

    if send_confirmation_email:
        try:
            email_lines = [
                f"Hello {order.customer_name},",
                "",
                "Thank you for shopping with SINGH GARMENTS.",
                f"Your order number is #{order.pk}.",
                "Payment received successfully.",
                "",
                "Order details:"
            ]

            for item in order.items.all():
                email_lines.append(
                    f"- {item.product_name} | Size: {item.size} | "
                    f"Color: {item.color} | Quantity: {item.quantity} | "
                    f"Price: Rs. {item.price}"
                )

            email_lines.extend([
                "",
                f"Total Amount: Rs. {order.total_amount}",
                "",
                "Thank you,",
                "SINGH GARMENTS"
            ])

            send_mail(
                subject=f"Order Confirmation #{order.pk} - SINGH GARMENTS",
                message="\\n".join(email_lines),
                from_email=None,
                recipient_list=[order.email],
                fail_silently=False
            )
        except Exception:
            logger.exception("Paid order confirmation email failed for order %s", order.pk)

    request.session['cart'] = {}
    request.session['cart_options'] = {}
    request.session['pending_payment_order_id'] = None
    request.session['last_order_id'] = order.pk

    return JsonResponse({
        'success': True,
        'redirect_url': reverse('order_success', kwargs={'pk': order.pk})
    })


def order_success(request, pk):
    order = get_object_or_404(Order, pk=pk)

    if order.user_id:
        if not request.user.is_authenticated or order.user_id != request.user.pk:
            return redirect('login')
    elif request.session.get('last_order_id') != order.pk:
        return redirect('home')

    return render(request, 'store/order_success.html', {'order': order})

from django.db.models import Q
from django.core.paginator import Paginator

def search_products(request):
    from django.db.models import F, DecimalField, Case, When

    query = request.GET.get('q', '').strip()
    category = request.GET.get('category', '').strip()
    min_price = request.GET.get('min_price', '').strip()
    max_price = request.GET.get('max_price', '').strip()
    sort = request.GET.get('sort', 'newest').strip()

    effective_price = Case(
        When(discount_price__isnull=False, then=F('discount_price')),
        default=F('price'),
        output_field=DecimalField(max_digits=10, decimal_places=2),
    )

    products = Product.objects.filter(available=True).annotate(
        effective_price=effective_price
    )

    if query:
        products = products.filter(
            Q(name__icontains=query) |
            Q(category__icontains=query) |
            Q(description__icontains=query)
        )

    if category in ('men', 'women', 'kids'):
        products = products.filter(category=category)

    try:
        if min_price:
            products = products.filter(effective_price__gte=float(min_price))
    except (ValueError, TypeError):
        min_price = ''

    try:
        if max_price:
            products = products.filter(effective_price__lte=float(max_price))
    except (ValueError, TypeError):
        max_price = ''

    sort_options = {
        'newest': '-created_at',
        'price_low': 'effective_price',
        'price_high': '-effective_price',
        'name': 'name',
    }
    if sort not in sort_options:
        sort = 'newest'

    products = products.order_by(sort_options[sort])

    paginator = Paginator(products, 8)
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(request, 'store/search_results.html', {
        'products': page_obj.object_list,
        'page_obj': page_obj,
        'query': query,
        'selected_category': category,
        'min_price': min_price,
        'max_price': max_price,
        'selected_sort': sort,
    })


def wishlist_toggle(request, pk):
    from django.shortcuts import redirect, get_object_or_404
    from .models import Product

    product = get_object_or_404(Product, pk=pk)
    wishlist = request.session.get('wishlist', [])
    product_id = str(product.pk)

    if product_id in wishlist:
        wishlist.remove(product_id)
    else:
        wishlist.append(product_id)

    request.session['wishlist'] = wishlist
    request.session.modified = True

    return redirect(request.META.get('HTTP_REFERER') or 'home')


def wishlist_view(request):
    from .models import Product

    wishlist_ids = request.session.get('wishlist', [])
    products_by_id = {
        str(product.pk): product
        for product in Product.objects.filter(pk__in=wishlist_ids, available=True)
    }
    products = [
        products_by_id[product_id]
        for product_id in wishlist_ids
        if product_id in products_by_id
    ]

    return render(request, 'store/wishlist.html', {'products': products})


class RegisterForm(UserCreationForm):
    email = forms.EmailField(required=True)

    class Meta(UserCreationForm.Meta):
        fields = ("username", "email")

    def clean_email(self):
        email = self.cleaned_data["email"]
        if get_user_model().objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("This email is already registered.")
        return email


def register(request):
    if request.user.is_authenticated:
        return redirect('account')

    form = RegisterForm(request.POST or None)

    if request.method == 'POST' and form.is_valid():
        user = form.save()
        login(request, user)
        return redirect('account')

    return render(request, 'store/register.html', {'form': form})


@login_required
def account_view(request):
    orders = request.user.orders.all().order_by('-created_at')

    return render(request, 'store/account.html', {
        'orders': orders,
    })
