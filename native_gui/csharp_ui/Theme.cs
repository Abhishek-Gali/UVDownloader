using System;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Shapes;

namespace UniversalVideoDownloader.NativeStudio
{
    /// <summary>
    /// Hallmark Obsidian &amp; Amber native WPF design system.
    /// Zero raw inline styles duplicated across views; every color, font, control template,
    /// and crisp vector geometry icon lives in this central token catalog.
    /// </summary>
    public static class Theme
    {
        // Surface tokens
        public static readonly SolidColorBrush BgRail = Frozen("#0D0F13");
        public static readonly SolidColorBrush BgCanvas = Frozen("#12151B");
        public static readonly SolidColorBrush BgCard = Frozen("#181C24");
        public static readonly SolidColorBrush BgElevated = Frozen("#1F242E");
        public static readonly SolidColorBrush BgHover = Frozen("#262C38");
        public static readonly SolidColorBrush BgScrim = Frozen("#CC090B0E");

        // Hairline rules
        public static readonly SolidColorBrush Rule = Frozen("#272D38");
        public static readonly SolidColorBrush RuleStrong = Frozen("#3A4353");

        // Text ink tokens
        public static readonly SolidColorBrush Ink = Frozen("#F2F4F8");
        public static readonly SolidColorBrush Ink2 = Frozen("#CBD2DC");
        public static readonly SolidColorBrush Muted = Frozen("#8E98A8");
        public static readonly SolidColorBrush Faint = Frozen("#5E6776");

        // Accent & semantic tones
        public static readonly SolidColorBrush Accent = Frozen("#F0B44A");
        public static readonly SolidColorBrush AccentHover = Frozen("#F6C56B");
        public static readonly SolidColorBrush AccentSoft = Frozen("#2F2413");
        public static readonly SolidColorBrush AccentInk = Frozen("#191205");

        public static readonly SolidColorBrush Cool = Frozen("#64B5F6");
        public static readonly SolidColorBrush CoolSoft = Frozen("#172638");

        public static readonly SolidColorBrush Ok = Frozen("#53C47C");
        public static readonly SolidColorBrush OkSoft = Frozen("#152A1E");

        public static readonly SolidColorBrush Bad = Frozen("#E86452");
        public static readonly SolidColorBrush BadSoft = Frozen("#2E1918");

        // Typography
        public static readonly FontFamily FontDisplay = new FontFamily("Segoe UI Variable Display, Segoe UI");
        public static readonly FontFamily FontBody = new FontFamily("Segoe UI Variable Text, Segoe UI");
        public static readonly FontFamily FontMono = new FontFamily("Cascadia Mono, Consolas, Courier New");

        // Crisp 24x24 geometric icon paths (zero emojis)
        public const string IconBolt = "M13 2L3 14h9l-1 8 10-12h-9l1-8z";
        public const string IconSeries = "M4 6h16M4 12h16M4 18h10";
        public const string IconSearch = "M21 21l-4.35-4.35M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16z";
        public const string IconQueue = "M12 2v12m0 0l-4-4m4 4l4-4M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2";
        public const string IconLibrary = "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z";
        public const string IconBell = "M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9M13.73 21a2 2 0 0 1-3.46 0";
        public const string IconActivity = "M22 12h-4l-3 9L9 3l-3 9H2";
        public const string IconTerminal = "M4 17l6-6-6-6M12 19h8";
        public const string IconRefresh = "M23 4v6h-6M1 20v-6h6M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15";
        public const string IconFolder = "M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z";
        public const string IconTrash = "M3 6h18M8 6V4h8v2m3 0l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6";
        public const string IconPlay = "M6 4l14 8-14 8V4z";
        public const string IconClose = "M18 6L6 18M6 6l12 12";
        public const string IconMinimize = "M5 12h14";
        public const string IconMaximize = "M5 5h14v14H5z";
        public const string IconSpark = "M12 3l1.9 5.8L20 11l-6.1 2.2L12 19l-1.9-5.8L4 11l6.1-2.2L12 3z";
        public const string IconShield = "M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z";
        public const string IconLink = "M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71";
        public const string IconCheck = "M20 6L9 17l-5-5";
        public const string IconPause = "M8 5v14M16 5v14";
        public const string IconCopy = "M9 9h10v10H9zM5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1";
        public const string IconCleanup = "M20 20H7L3 16c-.8-.8-.8-2 0-2.8L13.4 2.8c.8-.8 2-.8 2.8 0L21.2 7.8c.8.8.8 2 0 2.8L12 20";
        public const string IconLogo = "M12 2l8.66 5v10L12 22l-8.66-5V7L12 2zm0 5v7m0 0l-3.5-3.5M12 14l3.5-3.5";

        private static SolidColorBrush Frozen(string hex)
        {
            Color c = (Color)ColorConverter.ConvertFromString(hex);
            SolidColorBrush b = new SolidColorBrush(c);
            b.Freeze();
            return b;
        }

        public static Path MakeIcon(string pathData, double size, Brush stroke, double thickness)
        {
            Path p = new Path();
            p.Data = Geometry.Parse(pathData);
            p.Width = size;
            p.Height = size;
            p.Stretch = Stretch.Uniform;
            p.Stroke = stroke;
            p.StrokeThickness = thickness;
            p.StrokeStartLineCap = PenLineCap.Round;
            p.StrokeEndLineCap = PenLineCap.Round;
            p.StrokeLineJoin = PenLineJoin.Round;
            p.SnapsToDevicePixels = true;
            return p;
        }

        public static Border MakeChip(string text, Brush bg, Brush fg, Brush border)
        {
            Border b = new Border();
            b.Background = bg;
            b.BorderBrush = border;
            b.BorderThickness = new Thickness(1);
            b.CornerRadius = new CornerRadius(4);
            b.Padding = new Thickness(8, 3, 8, 3);
            b.VerticalAlignment = VerticalAlignment.Center;

            TextBlock tb = new TextBlock();
            tb.Text = text;
            tb.Foreground = fg;
            tb.FontFamily = FontBody;
            tb.FontSize = 11;
            tb.FontWeight = FontWeights.SemiBold;
            b.Child = tb;
            return b;
        }

        public static Border MakeCard(UIElement child, Thickness padding)
        {
            Border b = new Border();
            b.Background = BgCard;
            b.BorderBrush = Rule;
            b.BorderThickness = new Thickness(1);
            b.CornerRadius = new CornerRadius(8);
            b.Padding = padding;
            b.Child = child;
            return b;
        }

        public static TextBlock MakeSectionLabel(string text)
        {
            TextBlock tb = new TextBlock();
            tb.Text = text.ToUpperInvariant();
            tb.Foreground = Muted;
            tb.FontFamily = FontBody;
            tb.FontSize = 10.5;
            tb.FontWeight = FontWeights.SemiBold;
            tb.Margin = new Thickness(0, 0, 0, 6);
            return tb;
        }

        public static ResourceDictionary BuildResourceDictionary()
        {
            const string xaml = @"
<ResourceDictionary xmlns='http://schemas.microsoft.com/winfx/2006/xaml/presentation'
                    xmlns:x='http://schemas.microsoft.com/winfx/2006/xaml'>

  <!-- Color Palette -->
  <SolidColorBrush x:Key='BgRail' Color='#0D0F13'/>
  <SolidColorBrush x:Key='BgCanvas' Color='#12151B'/>
  <SolidColorBrush x:Key='BgCard' Color='#181C24'/>
  <SolidColorBrush x:Key='BgElevated' Color='#1F242E'/>
  <SolidColorBrush x:Key='BgHover' Color='#262C38'/>
  <SolidColorBrush x:Key='Rule' Color='#272D38'/>
  <SolidColorBrush x:Key='RuleStrong' Color='#3A4353'/>
  <SolidColorBrush x:Key='Ink' Color='#F2F4F8'/>
  <SolidColorBrush x:Key='Ink2' Color='#CBD2DC'/>
  <SolidColorBrush x:Key='Muted' Color='#8E98A8'/>
  <SolidColorBrush x:Key='Accent' Color='#F0B44A'/>
  <SolidColorBrush x:Key='AccentHover' Color='#F6C56B'/>
  <SolidColorBrush x:Key='AccentPressed' Color='#D99B32'/>
  <SolidColorBrush x:Key='AccentSoft' Color='#2F2413'/>
  <SolidColorBrush x:Key='AccentInk' Color='#191205'/>
  <SolidColorBrush x:Key='Cool' Color='#64B5F6'/>
  <SolidColorBrush x:Key='Ok' Color='#53C47C'/>
  <SolidColorBrush x:Key='Bad' Color='#E86452'/>
  <SolidColorBrush x:Key='BadSoft' Color='#2E1918'/>

  <!-- Focus visual -->
  <Style x:Key='DarkFocusVisual'>
    <Setter Property='Control.Template'>
      <Setter.Value>
        <ControlTemplate>
          <Rectangle Margin='-2' Stroke='#F0B44A' StrokeThickness='1.5' RadiusX='6' RadiusY='6'/>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>

  <!-- Primary Amber Button -->
  <Style x:Key='BtnPrimary' TargetType='Button'>
    <Setter Property='Background' Value='{StaticResource Accent}'/>
    <Setter Property='Foreground' Value='{StaticResource AccentInk}'/>
    <Setter Property='BorderBrush' Value='{StaticResource Accent}'/>
    <Setter Property='BorderThickness' Value='1'/>
    <Setter Property='FontFamily' Value='Segoe UI Variable Text, Segoe UI'/>
    <Setter Property='FontSize' Value='13'/>
    <Setter Property='FontWeight' Value='SemiBold'/>
    <Setter Property='Padding' Value='16,8'/>
    <Setter Property='Cursor' Value='Hand'/>
    <Setter Property='FocusVisualStyle' Value='{StaticResource DarkFocusVisual}'/>
    <Setter Property='Template'>
      <Setter.Value>
        <ControlTemplate TargetType='Button'>
          <Border x:Name='bd' Background='{TemplateBinding Background}' BorderBrush='{TemplateBinding BorderBrush}'
                  BorderThickness='{TemplateBinding BorderThickness}' CornerRadius='6' Padding='{TemplateBinding Padding}'>
            <ContentPresenter HorizontalAlignment='Center' VerticalAlignment='Center'/>
          </Border>
          <ControlTemplate.Triggers>
            <Trigger Property='IsMouseOver' Value='True'>
              <Setter TargetName='bd' Property='Background' Value='{StaticResource AccentHover}'/>
              <Setter TargetName='bd' Property='BorderBrush' Value='{StaticResource AccentHover}'/>
            </Trigger>
            <Trigger Property='IsPressed' Value='True'>
              <Setter TargetName='bd' Property='Background' Value='{StaticResource AccentPressed}'/>
            </Trigger>
            <Trigger Property='IsEnabled' Value='False'>
              <Setter TargetName='bd' Property='Opacity' Value='0.45'/>
            </Trigger>
          </ControlTemplate.Triggers>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>

  <!-- Outline Button -->
  <Style x:Key='BtnOutline' TargetType='Button'>
    <Setter Property='Background' Value='{StaticResource BgElevated}'/>
    <Setter Property='Foreground' Value='{StaticResource Ink2}'/>
    <Setter Property='BorderBrush' Value='{StaticResource RuleStrong}'/>
    <Setter Property='BorderThickness' Value='1'/>
    <Setter Property='FontFamily' Value='Segoe UI Variable Text, Segoe UI'/>
    <Setter Property='FontSize' Value='12.5'/>
    <Setter Property='FontWeight' Value='Medium'/>
    <Setter Property='Padding' Value='12,7'/>
    <Setter Property='Cursor' Value='Hand'/>
    <Setter Property='FocusVisualStyle' Value='{StaticResource DarkFocusVisual}'/>
    <Setter Property='Template'>
      <Setter.Value>
        <ControlTemplate TargetType='Button'>
          <Border x:Name='bd' Background='{TemplateBinding Background}' BorderBrush='{TemplateBinding BorderBrush}'
                  BorderThickness='{TemplateBinding BorderThickness}' CornerRadius='6' Padding='{TemplateBinding Padding}'>
            <ContentPresenter HorizontalAlignment='Center' VerticalAlignment='Center'/>
          </Border>
          <ControlTemplate.Triggers>
            <Trigger Property='IsMouseOver' Value='True'>
              <Setter TargetName='bd' Property='Background' Value='{StaticResource BgHover}'/>
              <Setter TargetName='bd' Property='BorderBrush' Value='{StaticResource Accent}'/>
              <Setter Property='Foreground' Value='{StaticResource Ink}'/>
            </Trigger>
            <Trigger Property='IsPressed' Value='True'>
              <Setter TargetName='bd' Property='Background' Value='{StaticResource BgCard}'/>
            </Trigger>
            <Trigger Property='IsEnabled' Value='False'>
              <Setter TargetName='bd' Property='Opacity' Value='0.4'/>
            </Trigger>
          </ControlTemplate.Triggers>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>

  <!-- Ghost Button -->
  <Style x:Key='BtnGhost' TargetType='Button'>
    <Setter Property='Background' Value='Transparent'/>
    <Setter Property='Foreground' Value='{StaticResource Muted}'/>
    <Setter Property='BorderThickness' Value='0'/>
    <Setter Property='FontFamily' Value='Segoe UI Variable Text, Segoe UI'/>
    <Setter Property='FontSize' Value='12.5'/>
    <Setter Property='FontWeight' Value='Medium'/>
    <Setter Property='Padding' Value='10,6'/>
    <Setter Property='Cursor' Value='Hand'/>
    <Setter Property='Template'>
      <Setter.Value>
        <ControlTemplate TargetType='Button'>
          <Border x:Name='bd' Background='{TemplateBinding Background}' CornerRadius='6' Padding='{TemplateBinding Padding}'>
            <ContentPresenter HorizontalAlignment='Center' VerticalAlignment='Center'/>
          </Border>
          <ControlTemplate.Triggers>
            <Trigger Property='IsMouseOver' Value='True'>
              <Setter TargetName='bd' Property='Background' Value='{StaticResource BgHover}'/>
              <Setter Property='Foreground' Value='{StaticResource Ink}'/>
            </Trigger>
          </ControlTemplate.Triggers>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>

  <!-- Danger Button -->
  <Style x:Key='BtnDanger' TargetType='Button'>
    <Setter Property='Background' Value='{StaticResource BadSoft}'/>
    <Setter Property='Foreground' Value='{StaticResource Bad}'/>
    <Setter Property='BorderBrush' Value='#5B2A26'/>
    <Setter Property='BorderThickness' Value='1'/>
    <Setter Property='FontFamily' Value='Segoe UI Variable Text, Segoe UI'/>
    <Setter Property='FontSize' Value='12'/>
    <Setter Property='FontWeight' Value='SemiBold'/>
    <Setter Property='Padding' Value='10,6'/>
    <Setter Property='Cursor' Value='Hand'/>
    <Setter Property='Template'>
      <Setter.Value>
        <ControlTemplate TargetType='Button'>
          <Border x:Name='bd' Background='{TemplateBinding Background}' BorderBrush='{TemplateBinding BorderBrush}'
                  BorderThickness='{TemplateBinding BorderThickness}' CornerRadius='6' Padding='{TemplateBinding Padding}'>
            <ContentPresenter HorizontalAlignment='Center' VerticalAlignment='Center'/>
          </Border>
          <ControlTemplate.Triggers>
            <Trigger Property='IsMouseOver' Value='True'>
              <Setter TargetName='bd' Property='Background' Value='#E86452'/>
              <Setter TargetName='bd' Property='BorderBrush' Value='#E86452'/>
              <Setter Property='Foreground' Value='#180B09'/>
            </Trigger>
          </ControlTemplate.Triggers>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>

  <!-- Titlebar buttons -->
  <Style x:Key='BtnTitle' TargetType='Button'>
    <Setter Property='Background' Value='Transparent'/>
    <Setter Property='Foreground' Value='{StaticResource Muted}'/>
    <Setter Property='Width' Value='42'/>
    <Setter Property='Height' Value='34'/>
    <Setter Property='BorderThickness' Value='0'/>
    <Setter Property='Cursor' Value='Hand'/>
    <Setter Property='Template'>
      <Setter.Value>
        <ControlTemplate TargetType='Button'>
          <Border x:Name='bd' Background='{TemplateBinding Background}'>
            <ContentPresenter HorizontalAlignment='Center' VerticalAlignment='Center'/>
          </Border>
          <ControlTemplate.Triggers>
            <Trigger Property='IsMouseOver' Value='True'>
              <Setter TargetName='bd' Property='Background' Value='{StaticResource BgHover}'/>
              <Setter Property='Foreground' Value='{StaticResource Ink}'/>
            </Trigger>
          </ControlTemplate.Triggers>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>

  <Style x:Key='BtnTitleClose' TargetType='Button' BasedOn='{StaticResource BtnTitle}'>
    <Setter Property='Template'>
      <Setter.Value>
        <ControlTemplate TargetType='Button'>
          <Border x:Name='bd' Background='{TemplateBinding Background}'>
            <ContentPresenter HorizontalAlignment='Center' VerticalAlignment='Center'/>
          </Border>
          <ControlTemplate.Triggers>
            <Trigger Property='IsMouseOver' Value='True'>
              <Setter TargetName='bd' Property='Background' Value='#D9483B'/>
              <Setter Property='Foreground' Value='#FFFFFF'/>
            </Trigger>
          </ControlTemplate.Triggers>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>

  <!-- Dark TextBox with built-in watermark placeholder (via Tag) -->
  <Style x:Key='DarkInput' TargetType='TextBox'>
    <Setter Property='Background' Value='#111419'/>
    <Setter Property='Foreground' Value='{StaticResource Ink}'/>
    <Setter Property='CaretBrush' Value='{StaticResource Accent}'/>
    <Setter Property='SelectionBrush' Value='#5E461D'/>
    <Setter Property='BorderBrush' Value='{StaticResource RuleStrong}'/>
    <Setter Property='BorderThickness' Value='1'/>
    <Setter Property='Padding' Value='10,7'/>
    <Setter Property='FontFamily' Value='Segoe UI Variable Text, Segoe UI'/>
    <Setter Property='FontSize' Value='13'/>
    <Setter Property='VerticalContentAlignment' Value='Center'/>
    <Setter Property='Template'>
      <Setter.Value>
        <ControlTemplate TargetType='TextBox'>
          <Border x:Name='bd' Background='{TemplateBinding Background}' BorderBrush='{TemplateBinding BorderBrush}'
                  BorderThickness='{TemplateBinding BorderThickness}' CornerRadius='6'>
            <Grid>
              <TextBlock x:Name='watermark' Text='{TemplateBinding Tag}' Foreground='#5E6776'
                         FontFamily='{TemplateBinding FontFamily}' FontSize='{TemplateBinding FontSize}'
                         Margin='{TemplateBinding Padding}' VerticalAlignment='{TemplateBinding VerticalContentAlignment}'
                         IsHitTestVisible='False' Visibility='Collapsed'/>
              <ScrollViewer x:Name='PART_ContentHost' Margin='0' VerticalAlignment='{TemplateBinding VerticalContentAlignment}'/>
            </Grid>
          </Border>
          <ControlTemplate.Triggers>
            <Trigger Property='Text' Value=''>
              <Setter TargetName='watermark' Property='Visibility' Value='Visible'/>
            </Trigger>
            <Trigger Property='IsMouseOver' Value='True'>
              <Setter TargetName='bd' Property='BorderBrush' Value='#4B5568'/>
            </Trigger>
            <Trigger Property='IsKeyboardFocused' Value='True'>
              <Setter TargetName='bd' Property='BorderBrush' Value='{StaticResource Accent}'/>
            </Trigger>
            <Trigger Property='IsEnabled' Value='False'>
              <Setter TargetName='bd' Property='Opacity' Value='0.5'/>
            </Trigger>
          </ControlTemplate.Triggers>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>

  <!-- Dark CheckBox -->
  <Style TargetType='CheckBox'>
    <Setter Property='Foreground' Value='{StaticResource Ink2}'/>
    <Setter Property='FontFamily' Value='Segoe UI Variable Text, Segoe UI'/>
    <Setter Property='FontSize' Value='12.5'/>
    <Setter Property='Cursor' Value='Hand'/>
    <Setter Property='Template'>
      <Setter.Value>
        <ControlTemplate TargetType='CheckBox'>
          <StackPanel Orientation='Horizontal' VerticalAlignment='Center'>
            <Border x:Name='box' Width='16' Height='16' CornerRadius='4' Background='#111419'
                    BorderBrush='{StaticResource RuleStrong}' BorderThickness='1' Margin='0,0,8,0'>
              <Path x:Name='chk' Data='M3.5 8.2L6.6 11.3L12.5 4.8' Stroke='{StaticResource AccentInk}'
                    StrokeThickness='2' StrokeStartLineCap='Round' StrokeEndLineCap='Round'
                    StrokeLineJoin='Round' Visibility='Collapsed'/>
            </Border>
            <ContentPresenter VerticalAlignment='Center'/>
          </StackPanel>
          <ControlTemplate.Triggers>
            <Trigger Property='IsChecked' Value='True'>
              <Setter TargetName='box' Property='Background' Value='{StaticResource Accent}'/>
              <Setter TargetName='box' Property='BorderBrush' Value='{StaticResource Accent}'/>
              <Setter TargetName='chk' Property='Visibility' Value='Visible'/>
            </Trigger>
            <Trigger Property='IsMouseOver' Value='True'>
              <Setter TargetName='box' Property='BorderBrush' Value='{StaticResource Accent}'/>
            </Trigger>
          </ControlTemplate.Triggers>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>

  <!-- Dark ProgressBar -->
  <Style x:Key='DarkProgress' TargetType='ProgressBar'>
    <Setter Property='Height' Value='6'/>
    <Setter Property='Background' Value='#222833'/>
    <Setter Property='Foreground' Value='{StaticResource Accent}'/>
    <Setter Property='BorderThickness' Value='0'/>
    <Setter Property='Template'>
      <Setter.Value>
        <ControlTemplate TargetType='ProgressBar'>
          <Grid>
            <Border x:Name='PART_Track' Background='{TemplateBinding Background}' CornerRadius='3'/>
            <Border x:Name='PART_Indicator' HorizontalAlignment='Left' Background='{TemplateBinding Foreground}' CornerRadius='3'/>
          </Grid>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>

  <!-- Sleek Thin Dark ScrollBar -->
  <Style x:Key='ThinThumb' TargetType='Thumb'>
    <Setter Property='Template'>
      <Setter.Value>
        <ControlTemplate TargetType='Thumb'>
          <Border x:Name='tb' Background='#343C4A' CornerRadius='3' Margin='1'/>
          <ControlTemplate.Triggers>
            <Trigger Property='IsMouseOver' Value='True'>
              <Setter TargetName='tb' Property='Background' Value='#4E586B'/>
            </Trigger>
            <Trigger Property='IsDragging' Value='True'>
              <Setter TargetName='tb' Property='Background' Value='{StaticResource Accent}'/>
            </Trigger>
          </ControlTemplate.Triggers>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>

  <Style TargetType='ScrollBar'>
    <Setter Property='Background' Value='Transparent'/>
    <Setter Property='Width' Value='8'/>
    <Setter Property='MinWidth' Value='8'/>
    <Setter Property='Template'>
      <Setter.Value>
        <ControlTemplate TargetType='ScrollBar'>
          <Grid Background='Transparent'>
            <Track x:Name='PART_Track' IsDirectionReversed='True'>
              <Track.Thumb>
                <Thumb Style='{StaticResource ThinThumb}'/>
              </Track.Thumb>
            </Track>
          </Grid>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
    <Style.Triggers>
      <Trigger Property='Orientation' Value='Horizontal'>
        <Setter Property='Height' Value='8'/>
        <Setter Property='MinHeight' Value='8'/>
        <Setter Property='Width' Value='Auto'/>
        <Setter Property='Template'>
          <Setter.Value>
            <ControlTemplate TargetType='ScrollBar'>
              <Grid Background='Transparent'>
                <Track x:Name='PART_Track' IsDirectionReversed='False'>
                  <Track.Thumb>
                    <Thumb Style='{StaticResource ThinThumb}'/>
                  </Track.Thumb>
                </Track>
              </Grid>
            </ControlTemplate>
          </Setter.Value>
        </Setter>
      </Trigger>
    </Style.Triggers>
  </Style>

  <!-- Dark ComboBoxItem -->
  <Style TargetType='ComboBoxItem'>
    <Setter Property='Background' Value='Transparent'/>
    <Setter Property='Foreground' Value='{StaticResource Ink2}'/>
    <Setter Property='Padding' Value='10,7'/>
    <Setter Property='FontFamily' Value='Segoe UI Variable Text, Segoe UI'/>
    <Setter Property='FontSize' Value='12.5'/>
    <Setter Property='Cursor' Value='Hand'/>
    <Setter Property='Template'>
      <Setter.Value>
        <ControlTemplate TargetType='ComboBoxItem'>
          <Border x:Name='bd' Background='{TemplateBinding Background}' CornerRadius='4' Margin='3,1' Padding='{TemplateBinding Padding}'>
            <ContentPresenter/>
          </Border>
          <ControlTemplate.Triggers>
            <Trigger Property='IsHighlighted' Value='True'>
              <Setter TargetName='bd' Property='Background' Value='{StaticResource BgHover}'/>
              <Setter Property='Foreground' Value='{StaticResource Ink}'/>
            </Trigger>
            <Trigger Property='IsSelected' Value='True'>
              <Setter TargetName='bd' Property='Background' Value='{StaticResource AccentSoft}'/>
              <Setter Property='Foreground' Value='{StaticResource Accent}'/>
            </Trigger>
          </ControlTemplate.Triggers>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>

  <!-- Dark ComboBox -->
  <Style TargetType='ComboBox'>
    <Setter Property='Background' Value='#111419'/>
    <Setter Property='Foreground' Value='{StaticResource Ink}'/>
    <Setter Property='BorderBrush' Value='{StaticResource RuleStrong}'/>
    <Setter Property='BorderThickness' Value='1'/>
    <Setter Property='Padding' Value='10,6'/>
    <Setter Property='FontFamily' Value='Segoe UI Variable Text, Segoe UI'/>
    <Setter Property='FontSize' Value='12.5'/>
    <Setter Property='MinHeight' Value='34'/>
    <Setter Property='Cursor' Value='Hand'/>
    <Setter Property='Template'>
      <Setter.Value>
        <ControlTemplate TargetType='ComboBox'>
          <Grid>
            <ToggleButton x:Name='ToggleBtn' Focusable='False'
                          IsChecked='{Binding Path=IsDropDownOpen, Mode=TwoWay, RelativeSource={RelativeSource TemplatedParent}}'
                          ClickMode='Press'>
              <ToggleButton.Template>
                <ControlTemplate TargetType='ToggleButton'>
                  <Border x:Name='bd' Background='#111419' BorderBrush='#3A4353' BorderThickness='1' CornerRadius='6'>
                    <Grid>
                      <Grid.ColumnDefinitions>
                        <ColumnDefinition Width='*'/>
                        <ColumnDefinition Width='28'/>
                      </Grid.ColumnDefinitions>
                      <Path Grid.Column='1' Data='M6 9l6 6 6-6' Stroke='#8E98A8' StrokeThickness='1.8'
                            Width='12' Height='12' Stretch='Uniform' HorizontalAlignment='Center' VerticalAlignment='Center'
                            StrokeStartLineCap='Round' StrokeEndLineCap='Round' StrokeLineJoin='Round'/>
                    </Grid>
                  </Border>
                  <ControlTemplate.Triggers>
                    <Trigger Property='IsMouseOver' Value='True'>
                      <Setter TargetName='bd' Property='BorderBrush' Value='#F0B44A'/>
                    </Trigger>
                    <Trigger Property='IsChecked' Value='True'>
                      <Setter TargetName='bd' Property='BorderBrush' Value='#F0B44A'/>
                    </Trigger>
                  </ControlTemplate.Triggers>
                </ControlTemplate>
              </ToggleButton.Template>
            </ToggleButton>
            <ContentPresenter Margin='10,0,28,0' VerticalAlignment='Center' HorizontalAlignment='Left'
                              IsHitTestVisible='False'
                              Content='{TemplateBinding SelectionBoxItem}'
                              ContentTemplate='{TemplateBinding SelectionBoxItemTemplate}'/>
            <Popup x:Name='Popup' Placement='Bottom' IsOpen='{TemplateBinding IsDropDownOpen}'
                   AllowsTransparency='True' Focusable='False' PopupAnimation='Fade'>
              <Border Margin='0,4,0,0' MinWidth='{TemplateBinding ActualWidth}' MaxHeight='280'
                      Background='#181C24' BorderBrush='#3A4353' BorderThickness='1' CornerRadius='6' Padding='2,3'>
                <ScrollViewer VerticalScrollBarVisibility='Auto'>
                  <ItemsPresenter/>
                </ScrollViewer>
              </Border>
            </Popup>
          </Grid>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>

</ResourceDictionary>";

            return (ResourceDictionary)XamlReader.Parse(xaml);
        }

        public static Button MakeStyledButton(string text, string styleKey, ResourceDictionary rd)
        {
            Button btn = new Button();
            btn.Content = text;
            btn.Style = (Style)rd[styleKey];
            return btn;
        }

        public static Button MakeIconTextButton(string iconPath, string text, string styleKey, ResourceDictionary rd, Brush iconColor)
        {
            Button btn = new Button();
            btn.Style = (Style)rd[styleKey];
            StackPanel sp = new StackPanel();
            sp.Orientation = Orientation.Horizontal;
            sp.VerticalAlignment = VerticalAlignment.Center;
            Path p = MakeIcon(iconPath, 13, iconColor, 1.8);
            p.Margin = new Thickness(0, 0, 7, 0);
            TextBlock tb = new TextBlock();
            tb.Text = text;
            tb.VerticalAlignment = VerticalAlignment.Center;
            sp.Children.Add(p);
            sp.Children.Add(tb);
            btn.Content = sp;
            return btn;
        }

        public static TextBox MakeInput(string text, ResourceDictionary rd)
        {
            TextBox tb = new TextBox();
            tb.Text = text ?? string.Empty;
            tb.Style = (Style)rd["DarkInput"];
            return tb;
        }

        public static ComboBox MakeCombo(string[] labels, string[] values, int selectedIndex)
        {
            ComboBox cb = new ComboBox();
            for (int i = 0; i < labels.Length; i++)
            {
                ComboBoxItem item = new ComboBoxItem();
                item.Content = labels[i];
                item.Tag = (values != null && i < values.Length) ? values[i] : labels[i];
                cb.Items.Add(item);
            }
            if (cb.Items.Count > 0)
            {
                cb.SelectedIndex = Math.Max(0, Math.Min(selectedIndex, cb.Items.Count - 1));
            }
            return cb;
        }

        public static string GetComboValue(ComboBox cb)
        {
            if (cb == null)
            {
                return string.Empty;
            }
            ComboBoxItem item = cb.SelectedItem as ComboBoxItem;
            if (item != null && item.Tag != null)
            {
                return Convert.ToString(item.Tag);
            }
            return string.Empty;
        }

        public static UIElement MakeLabeledField(string label, UIElement control)
        {
            StackPanel sp = new StackPanel();
            sp.Children.Add(MakeSectionLabel(label));
            sp.Children.Add(control);
            return sp;
        }
    }
}
