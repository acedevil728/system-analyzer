using System.Windows;
using Company.Order.Wpf.Services;

namespace Company.Order.Wpf.Views
{
    public partial class OrderHistoryWindow : Window
    {
        private readonly OrderApiClient _api = new OrderApiClient();

        public OrderHistoryWindow()
        {
            InitializeComponent();
        }

        private async void BtnSearch_Click(object sender, RoutedEventArgs e)
        {
            var list = await _api.GetHistoryAsync(txtOrderNo.Text);
            DataContext = new { Histories = list };
        }
    }
}
